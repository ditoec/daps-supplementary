"""Coordinator against fake ComfyUI workers (real DAPS nodes, fake model nodes; no GPU)."""
import json
import threading
import time
import urllib.request

import pytest

from daps import handoff, loadgen, memcap, policies, workloads
from daps.coordinator import Coordinator, Refused, Worker
from daps.comfyclient import ComfyClient
from orchestrator.events import EventLog
from tests.unit import synth
from tests.unit.fakecomfy import FakeComfy

SPEC = [("a", "o1", "fast", 24), ("b", "o2", "fast", 24), ("c", "o3", "slow", 32), ("v", "o4", "fast", 24)]
# two verifier-only nodes (one per device type), so every policy, which may use all four
# providers, still has an independent calibrated verifier
VERIFIERS = [("vf", "o8", "fast", 24, {"can_provide": False}), ("vs", "o9", "slow", 24, {"can_provide": False})]


@pytest.fixture(autouse=True)
def capped():
    memcap.reset()
    memcap.STATE.cap_gb, memcap.STATE.total_gb, memcap.STATE.fraction = 1.0, 1.0, 1.0   # fake workers run capped
    yield
    memcap.reset()


@pytest.fixture
def cluster(tmp_path):
    fakes, workers = {}, []
    prov = synth.pool(SPEC + VERIFIERS)
    for p in prov:
        f = FakeComfy(tmp_path / p.id)
        fakes[p.id] = f
        workers.append(Worker(p, f.url, f.handoff_ep))
    yield prov, fakes, workers
    for f in fakes.values():
        f.stop()


def coord(workers, prov, policy="D", tmp_path=None, **vkw):
    st = synth.state("home100m40ms", prov, **vkw)
    log = EventLog(tmp_path / "events.jsonl" if tmp_path else None)
    return Coordinator(workers, policies.get(policy), st, log=log, poll_s=0.005, job_timeout_s=30)


def image_bytes(fakes, rec):
    (img,) = rec.images
    for f in fakes.values():
        if img["filename"] in f.files:
            return f.files[img["filename"]]
    raise AssertionError("image not found")


def whole_image(fakes, wf):
    f = next(iter(fakes.values()))
    c = ComfyClient(f.url)
    h = c.wait(c.submit(wf), timeout_s=30, poll_s=0.005)
    assert ComfyClient.ok(h), h
    (img,) = ComfyClient.output_images(h)
    return c.view(img["filename"])


@pytest.mark.parametrize("wid", workloads.WORKFLOW_IDS)
@pytest.mark.parametrize("name", policies.NAMES)
def test_end_to_end_every_workload_every_policy(cluster, wid, name):
    prov, fakes, workers = cluster
    wf = workloads.instantiate(wid, ["p1", "p2", "p3", "p4"], 5, f"job-{wid}-{name}")
    co = coord(workers, prov, name)
    try:
        rec = co.run_job(f"job-{wid}-{name}", wf, wid)
    except Refused:
        pytest.skip(f"{name} gave no feasible plan on this pool")
    assert rec.status == "done", [(s, r.state, r.error) for s, r in rec.subs.items()]
    # the image of the partitioned run is bit-identical to the whole workflow on one worker
    assert image_bytes(fakes, rec) == whole_image(fakes, wf)
    for r in rec.subs.values():
        assert r.root and len(r.root) == 64
    assert [op[0] for op in co.escrow.ops()].count("release") == rec.plan.K


def test_split_really_happens_and_digests_are_checked(cluster, tmp_path):
    prov, fakes, workers = cluster
    wf = workloads.instantiate("W3", ["a", "b", "c", "d"], 1, "job-w3")
    co = coord(workers, prov, "D", tmp_path)          # D keeps an independent verifier free
    rec = co.run_job("job-w3", wf, "W3")
    assert rec.status == "done" and rec.plan.K > 1
    ev = [json.loads(line) for line in (tmp_path / "events.jsonl").read_text().splitlines()]
    for e in ev:                                         # ESJ orchestrator/events.py format
        assert {"t", "mono", "source", "event"} <= set(e) and e["source"] == "offchain"
    done = [e for e in ev if e["event"] == "subjob_done"]
    assert len(done) == rec.plan.K and any(e["digests"] for e in done)
    assert ev[-1]["event"] == "job_done"


def test_non_allowlisted_node_is_refused(cluster, tmp_path):
    prov, fakes, workers = cluster
    wf = workloads.instantiate("W1", "x", 0, "job-bad")
    wf["99"] = {"class_type": "SomeCustomNode", "inputs": {}}
    co = coord(workers, prov, "D", tmp_path)
    with pytest.raises(Refused, match="allowlist"):
        co.run_job("job-bad", wf, "W1")
    assert not any(c == ("POST", "/prompt") for f in fakes.values() for c in f.calls)
    assert json.loads((tmp_path / "events.jsonl").read_text().splitlines()[-1])["event"] == "job_refused"


def test_worker_proxy_refuses_non_allowlisted_prompt(cluster):
    from daps.workerproxy import WorkerProxy
    prov, fakes, workers = cluster
    f = fakes["a"]
    px = WorkerProxy(f.url, "127.0.0.1", 0)
    url = px.start()
    try:
        bad = {"prompt": {"1": {"class_type": "EvilNode", "inputs": {}}}}
        req = urllib.request.Request(url + "/prompt", data=json.dumps(bad).encode(), method="POST",
                                     headers={"Content-Type": "application/json"})
        with pytest.raises(urllib.error.HTTPError) as e:
            urllib.request.urlopen(req)
        assert e.value.code == 403
        assert ("POST", "/prompt") not in f.calls             # never reached ComfyUI
        ok = ComfyClient(url)
        h = ok.wait(ok.submit(workloads.instantiate("W1", "x", 0, "via-proxy")), timeout_s=30)
        assert ComfyClient.ok(h)
    finally:
        px.stop()


def test_tampered_handoff_fails_the_subjob(cluster, tmp_path):
    prov, fakes, workers = cluster
    wf = workloads.instantiate("W1", "x", 2, "job-tamper")
    co = coord(workers, prov, "D", tmp_path)
    rec = co.submit("job-tamper", wf, "W1")
    assert rec.plan.K > 1
    orig = co._dispatch

    def tamper_then_dispatch(rec_, sid):        # corrupt every delivered hand-off before its receiver runs
        for f in fakes.values():
            for p in (f.root / "in" / "job-tamper").glob("*.safetensors"):
                b = bytearray(p.read_bytes())
                b[-1] ^= 0xFF
                p.write_bytes(bytes(b))
        orig(rec_, sid)

    co._dispatch = tamper_then_dispatch
    rec = co.run("job-tamper")
    assert rec.status == "failed"
    ev = [json.loads(line)["event"] for line in (tmp_path / "events.jsonl").read_text().splitlines()]
    assert "handoff_rejected" in ev


def test_reclaim_mid_job_replaces_and_keeps_finished_work(tmp_path):
    prov = synth.pool(SPEC)
    fakes = {p.id: FakeComfy(tmp_path / p.id, node_sleep_s=0.05) for p in prov}
    workers = [Worker(p, fakes[p.id].url, fakes[p.id].handoff_ep) for p in prov]
    try:
        wf = workloads.instantiate("W1", "x", 3, "job-rc")
        whole = whole_image(fakes, wf)
        co = coord(workers, prov, "D", tmp_path)
        rec = co.submit("job-rc", wf, "W1")
        assert rec.plan.K > 1
        last = rec.plan.subjobs[-1]
        victim = last.provider
        t = threading.Thread(target=co.run, args=("job-rc",))
        t.start()
        # wait until the last sub-job is running, then the owner takes the card back
        for _ in range(2000):
            if rec.subs[last.id].state == "running":
                break
            time.sleep(0.002)
        tty = co.reclaim(victim)
        t.join(timeout=30)
        assert rec.status == "done"
        assert image_bytes(fakes, rec) == whole
        assert rec.subs[last.id].provider != victim and rec.subs[last.id].attempts == 2
        for sj in rec.plan.subjobs[:-1]:
            assert rec.subs[sj.id].attempts == 1           # finished sub-jobs not re-run
        assert ("POST", "/interrupt") in fakes[victim].calls and ("POST", "/free") in fakes[victim].calls
        assert tty >= 0
        ev = [json.loads(line) for line in (tmp_path / "events.jsonl").read_text().splitlines()]
        kinds = [e["event"] for e in ev]
        assert "reclaimed" in kinds and "replaced" in kinds
        assert [op[0] for op in co.escrow.ops("job-rc")].count("release") == rec.plan.K
    finally:
        for f in fakes.values():
            f.stop()


def test_timeout_to_refund_when_no_worker_left(cluster, tmp_path):
    prov, fakes, workers = cluster
    wf = workloads.instantiate("W1", "x", 4, "job-to")
    co = coord(workers, prov, "D", tmp_path)
    co.job_timeout_s = 0.5
    rec = co.submit("job-to", wf, "W1")
    for pid in list(co.W):
        co.reclaim(pid)
    rec = co.run("job-to")
    assert rec.status == "refunded"
    assert all(op[0] in ("create", "refund") for op in co.escrow.ops("job-to"))


def test_loadgen_is_seeded():
    a = loadgen.generate(7, 0.05, 600, {"W1": 2, "W3": 1}, ["p1", "p2", "p3"])
    b = loadgen.generate(7, 0.05, 600, {"W1": 2, "W3": 1}, ["p1", "p2", "p3"])
    assert a == b and a and all(x["t"] <= 600 for x in a)
    assert {x["workflow_id"] for x in a} <= {"W1", "W3"}
    assert all(len(x["prompts"]) == (4 if x["workflow_id"] == "W3" else 1) for x in a)
    assert loadgen.generate(8, 0.05, 600, {"W1": 1}, ["p"]) != a
    with pytest.raises(ValueError):
        loadgen.generate(1, 1, 10, {"W1": 1}, [])


def test_unreachable_worker_counts_as_reclaim_and_trace_driver(tmp_path):
    """spark_run.py stopping the container = the worker stops answering: after unreachable_after_s the
    coordinator treats it as a reclaim (reclaim_source spark_run) and re-places; a trace-driven reclaim
    fires through TraceDriver; work lost and re-placement delay are logged."""
    from daps.availability import Trace, TraceDriver
    prov = synth.pool(SPEC + VERIFIERS)
    fakes = {p.id: FakeComfy(tmp_path / p.id, node_sleep_s=0.05) for p in prov}
    workers = [Worker(p, fakes[p.id].url, fakes[p.id].handoff_ep) for p in prov]
    try:
        wf = workloads.instantiate("W1", "x", 9, "job-sr")
        whole = whole_image(fakes, wf)
        co = coord(workers, prov, "D", tmp_path)
        co.unreachable_after_s = 0.2
        rec = co.submit("job-sr", wf, "W1")
        last = rec.plan.subjobs[-1]
        victim = last.provider
        t = threading.Thread(target=co.run, args=("job-sr",))
        t.start()
        for _ in range(4000):
            if rec.subs[last.id].state == "running":
                break
            time.sleep(0.002)
        fakes[victim].httpd.shutdown()                      # the container is stopped
        fakes[victim].httpd.server_close()
        t.join(timeout=30)
        assert rec.status == "done" and image_bytes(fakes, rec) == whole
        ev = [json.loads(line) for line in (tmp_path / "events.jsonl").read_text().splitlines()]
        rc = [e for e in ev if e["event"] == "reclaimed"]
        assert rc and rc[0]["reclaim_source"] == "spark_run" and rc[0]["provider"] == victim
        assert any(v > 0 for v in rc[0]["work_lost_s"].values())
        assert any("replacement_delay_s" in e for e in ev if e["event"] == "subjob_dispatched")
        # trace-driven reclaim and return
        other = next(p for p in ("a", "b", "c") if p != victim)
        tr = Trace((0.0, 10.0), {other: [(0.1, 0.3)]})
        drv = TraceDriver(co, tr, speed=1.0).start()
        time.sleep(0.6)
        drv.stop()
        assert [e.kind for e in drv.fired] == ["reclaim", "return"] and co.W[other].available
    finally:
        for pid, f in fakes.items():
            if pid != victim:
                f.stop()
            else:
                f.handoff.stop()
