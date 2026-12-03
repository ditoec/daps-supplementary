"""Gaps E4/E5 (2026-12-01): plain-KSampler honest variation, and rented pods as workers next to the Sparks.

* E4: ``daps.hv`` with ``samplers=True`` studies only the plain KSampler units (latents compared).
* E5: worker tokens on the hand-off server and the allowlist proxy (a pod is reachable from the internet);
  the coordinator relays hand-offs that a sender cannot push itself (pods cannot reach the Sparks);
  a whole testbed cell through ``tools/testbed_run.py`` with token-protected "pods" and relayed "Sparks".
All on fake workers (no GPU)."""
import json
import secrets
import sys
import urllib.error
import urllib.request
from pathlib import Path

import pytest
import torch

from daps import handoff, hv, memcap, policies, workloads
from daps.comfyclient import ComfyClient
from daps.coordinator import Coordinator, Worker
from daps.analysis import hv_nodes
from daps.workerproxy import WorkerProxy
from orchestrator.events import EventLog
from tests.unit import synth
from tests.unit.fakecomfy import FakeComfy

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "tools"))
import testbed_run  # noqa: E402

import comfyui_daps.nodes as daps_nodes  # noqa: E402


@pytest.fixture(autouse=True)
def capped():
    memcap.reset()
    memcap.STATE.cap_gb, memcap.STATE.total_gb, memcap.STATE.fraction = 1.0, 1.0, 1.0
    yield
    memcap.reset()


# ------------------------------------------------------------------ E4
def test_sampler_mode_selects_only_plain_ksampler_units():
    for wid, n in (("W1", 0), ("W2", 1), ("W3", 0), ("W4", 1), ("W5", 1)):
        dag = workloads.load(wid)
        units = hv.units_to_study(dag, samplers=True)
        assert len(units) == n, wid
        assert all({dag.nodes[x].class_type for x in u} == {"KSampler"} for u in units)
    # the default (non-sampler) selection is unchanged
    dag = workloads.load("W4")
    assert all(not {dag.nodes[x].class_type for x in u} & {"KSampler", "KSamplerTrajectory"}
               for u in hv.units_to_study(dag))


def _run_dir(root, rid, device):
    d = root / rid
    d.mkdir(parents=True)
    (d / "manifest.json").write_text(json.dumps({"run_id": rid, "device": device, "evidence_level": "testbed"}))
    (d / "summary.json").write_text("{}")
    return d


def test_plain_sampler_inputs_replay_and_compare(tmp_path):
    f = {"ref": FakeComfy(tmp_path / "ref"), "a": FakeComfy(tmp_path / "a"),
         "b": FakeComfy(tmp_path / "b", perturb={"KSampler": 1e-3})}
    try:
        runs = tmp_path / "runs"
        ref = _run_dir(runs, "ks-inputs", "ref")
        idx = hv.make_inputs(ComfyClient(f["ref"].url), f["ref"].handoff_ep, "W2", ["p0", "p1"], 0, ref, samplers=True)
        assert idx["samplers"] == "plain" and {tuple(i["node_types"]) for i in idx["items"]} == {("KSampler",)}
        assert all(i["inputs"] for i in idx["items"])       # the refiner's latent and conditioning are committed
        for dev in ("a", "b"):
            out = hv.run_device(ComfyClient(f[dev].url), f[dev].handoff_ep, ref, _run_dir(runs, f"ks-{dev}", dev))
            assert all("outputs" in i for i in out["items"])
        rows = {r["node_type"]: r for r in hv_nodes.build([("ks-a", "ks-b")], scope="generation", runs=runs)["rows"]}
        assert set(rows) == {"KSampler"}
        assert rows["KSampler"]["bitwise_equal_fraction"] == 0.0 and rows["KSampler"]["rel_l2_median"] > 0
    finally:
        for x in f.values():
            x.stop()


# ------------------------------------------------------------------ E5: tokens
def test_handoff_server_with_token(tmp_path):
    tok = secrets.token_hex(16)
    srv = handoff.Server(handoff.Store(tmp_path / "in"), "127.0.0.1", 0, outbox=handoff.Store(tmp_path / "out"), token=tok)
    host, port = srv.start()
    try:
        h = handoff.encode("job1", "n1=>s2", "LATENT", {"samples": torch.zeros(1, 4, 8, 8)})
        with pytest.raises(handoff.HandoffRejected, match="403"):
            handoff.push(f"{host}:{port}", h)                       # no token
        with pytest.raises(handoff.HandoffRejected, match="403"):
            handoff.push(f"{host}:{port}/t/{'0' * 32}", h)          # wrong token
        handoff.push(f"{host}:{port}/t/{tok}", h)
        assert handoff.Store(tmp_path / "in").get("job1", "n1=>s2", 1) == h.data
        handoff.Store(tmp_path / "out").put("job1", "n1=>s2", h.data)
        assert handoff.fetch(f"{host}:{port}/t/{tok}", "job1", "n1=>s2") == h.data
        with pytest.raises(handoff.HandoffRejected):
            handoff.fetch(f"{host}:{port}", "job1", "n1=>s2")
    finally:
        srv.stop()
    assert handoff.split_endpoint("10.0.0.1:47103") == ("10.0.0.1", 47103, "")
    assert handoff.split_endpoint("10.0.0.1:47103/t/abc") == ("10.0.0.1", 47103, "/t/abc")


def test_worker_proxy_with_token(tmp_path):
    f = FakeComfy(tmp_path / "w")
    tok = secrets.token_hex(16)
    px = WorkerProxy(f.url, "127.0.0.1", 0, token=tok)
    url = px.start()
    try:
        with pytest.raises(urllib.error.HTTPError) as e:
            urllib.request.urlopen(url + "/system_stats")
        assert e.value.code == 403
        c = ComfyClient(f"{url}/t/{tok}")
        h = c.wait(c.submit(workloads.instantiate("W1", "x", 0, "via-token")), timeout_s=30)
        assert ComfyClient.ok(h)
        bad = {"prompt": {"1": {"class_type": "EvilNode", "inputs": {}}}}
        req = urllib.request.Request(f"{url}/t/{tok}/prompt", data=json.dumps(bad).encode(), method="POST",
                                     headers={"Content-Type": "application/json"})
        with pytest.raises(urllib.error.HTTPError) as e:
            urllib.request.urlopen(req)
        assert e.value.code == 403                                  # the allowlist still applies behind the token
    finally:
        px.stop()
        f.stop()


# ------------------------------------------------------------------ E5: relay
SPEC = [("s1", "o1", "fast", 24), ("s2", "o2", "fast", 24), ("p1", "o3", "slow", 32), ("p2", "o4", "fast", 24)]
VERIFIERS = [("vf", "o8", "fast", 24, {"can_provide": False}), ("vs", "o9", "slow", 24, {"can_provide": False})]


def _mixed_cluster(tmp_path):
    """s1, s2 = "Sparks" (private, net 'sparks'); p1, p2 = "pods" (public, token-protected)."""
    prov = synth.pool(SPEC + VERIFIERS)
    fakes, workers, proxies, tok = {}, [], [], secrets.token_hex(16)
    for p in prov:
        pod = p.id.startswith("p")
        f = FakeComfy(tmp_path / p.id, token=tok if pod else None)
        fakes[p.id] = f
        url = f.url
        if pod:
            px = WorkerProxy(f.url, "127.0.0.1", 0, token=tok)
            proxies.append(px)
            url = px.start() + f"/t/{tok}"
        workers.append(Worker(p, url, f.handoff_ep, public=pod or p.id.startswith("v"), net="" if pod else "sparks"))
    return prov, fakes, workers, proxies


def test_pod_handoffs_to_sparks_are_relayed(tmp_path, monkeypatch):
    prov, fakes, workers, proxies = _mixed_cluster(tmp_path)
    spark_eps = {fakes[i].handoff_ep for i in ("s1", "s2")}
    pod_roots = {str(fakes[i].root) for i in ("p1", "p2")}
    direct_from_pods = []
    real_push = handoff.push

    def spy(endpoint, h, *a, **k):
        if daps_nodes.ROOT_OVERRIDE.get() in pod_roots and endpoint in spark_eps:
            direct_from_pods.append(endpoint)
        return real_push(endpoint, h, *a, **k)
    monkeypatch.setattr(handoff, "push", spy)
    try:
        relayed = 0
        for wid in ("W3", "W2", "W4", "W1"):
            log = tmp_path / f"ev-{wid}.jsonl"
            co = Coordinator(workers, policies.get("D"), synth.state("home100m40ms", prov), log=EventLog(log),
                             poll_s=0.005, job_timeout_s=60)
            wf = workloads.instantiate(wid, ["a", "b", "c", "d"], 3, f"job-{wid}")
            rec = co.run_job(f"job-{wid}", wf, wid)
            assert rec.status == "done", [(s, r.state, r.error) for s, r in rec.subs.items()]
            ev = [json.loads(x) for x in log.read_text().splitlines()]
            relayed += sum(1 for e in ev if e["event"] == "handoff_resent" and e.get("relay"))
        assert not direct_from_pods                  # a pod never pushed to a Spark itself
        assert relayed > 0                           # and the coordinator relayed at least one hand-off
    finally:
        for px in proxies:
            px.stop()
        for f in fakes.values():
            f.stop()


def test_default_workers_keep_direct_pushes(tmp_path):
    prov = synth.pool(SPEC + VERIFIERS)
    fakes = {p.id: FakeComfy(tmp_path / p.id) for p in prov}
    try:
        workers = [Worker(p, fakes[p.id].url, fakes[p.id].handoff_ep) for p in prov]
        log = tmp_path / "ev.jsonl"
        co = Coordinator(workers, policies.get("D"), synth.state("home100m40ms", prov), log=EventLog(log),
                         poll_s=0.005, job_timeout_s=60)
        rec = co.run_job("job-w3", workloads.instantiate("W3", ["a", "b", "c", "d"], 1, "job-w3"), "W3")
        assert rec.status == "done" and rec.plan.K > 1
        assert not any(json.loads(x)["event"] == "handoff_resent" for x in log.read_text().splitlines())
    finally:
        for f in fakes.values():
            f.stop()


# ------------------------------------------------------------------ E5: dry run of a testbed cell
def test_testbed_cell_with_pods_and_relayed_sparks(tmp_path, monkeypatch):
    from daps import paths
    monkeypatch.setattr(paths, "RUNS", tmp_path / "runs")
    tok = secrets.token_hex(16)
    v = synth.vcfg()
    dev_a, dev_b = sorted(v.calibrated_pairs)[0]
    sparks = [FakeComfy(tmp_path / f"s{i}", node_sleep_s=0.005) for i in range(2)]
    pods = [FakeComfy(tmp_path / f"p{i}", node_sleep_s=0.005, token=tok) for i in range(2)]
    proxies = [WorkerProxy(f.url, "127.0.0.1", 0, token=tok) for f in pods]
    try:
        purls = [px.start() + f"/t/{tok}" for px in proxies]
        prof = synth.profiles()
        (tmp_path / "p.json").write_text(json.dumps({"nodes": prof.nodes, "models": prof.models, "outputs": prof.outputs}))
        vj = {k: getattr(v, k) for k in v.__dataclass_fields__ if k != "calibrated_pairs"}
        vj["calibrated_pairs"] = sorted(v.calibrated_pairs)
        (tmp_path / "v.json").write_text(json.dumps(vj))
        ws = [{"id": f"spark{i}", "owner": f"os{i}", "device": dev_a, "mem_cap_gb": 24, "url": f.url,
               "handoff": f.handoff_ep, "public": False, "net": "sparks"} for i, f in enumerate(sparks)]
        ws += [{"id": f"pod{i}", "owner": f"op{i}", "device": dev_a, "mem_cap_gb": 24, "url": purls[i],
                "handoff": f.handoff_ep} for i, f in enumerate(pods)]
        (tmp_path / "w.json").write_text(json.dumps({"workers": ws, "verifier": {"id": "v", "owner": "ov", "device": dev_b}}))
        (tmp_path / "g.json").write_text(json.dumps({"cells": [
            {"name": "e5-w2-d", "workflow": "W2", "policy": "D", "link_profile": "fabric", "reps": 2},
            {"name": "e5-w2-p0", "workflow": "W2", "policy": "P0", "link_profile": "fabric", "reps": 2}]}))
        links = {"schema": "daps.links_measured/v1", "pairs": {}}
        ids = [w["id"] for w in ws]
        for i, a in enumerate(ids):
            for b in ids[i + 1:]:
                g = {"up_mbps": {"median": 200.0}, "down_mbps": {"median": 200.0}}
                links["pairs"][f"{a}|{b}"] = {"rtt_ms": {"median": 1.0 if a[0] == b[0] else 180.0},
                                              "goodput": {"50MB": g}}
        (tmp_path / "links.json").write_text(json.dumps(links))
        (tmp_path / "prompts_dev.txt").write_text("1\ta red apple\n2\ta blue car\n")
        monkeypatch.setattr(sys, "argv", ["testbed_run.py", "--grid", str(tmp_path / "g.json"),
                                          "--workers", str(tmp_path / "w.json"), "--profiles", str(tmp_path / "p.json"),
                                          "--verification", str(tmp_path / "v.json"), "--links", str(tmp_path / "links.json"),
                                          "--prompts", str(tmp_path / "prompts_dev.txt"), "--cap", "24", "--wp", "wpD3"])
        assert testbed_run.main() == 0
        runs = sorted((tmp_path / "runs").iterdir())
        assert len(runs) == 2
        ev = [json.loads(x) for r in runs for x in (r / "events.jsonl").read_text().splitlines()]
        used = {e["provider"] for e in ev if e["event"] == "subjob_dispatched"}
        assert used & {"pod0", "pod1"} and used & {"spark0", "spark1"}      # a mixed pool really ran
        assert any(e.get("relay") for e in ev)                              # pod -> Spark went through the coordinator
        for run in runs:
            s = json.loads((run / "summary.json").read_text())
            assert s["n"] == 2 and all(r["status"] == "done" for r in s["requests"]), s["requests"]
            text = "".join(p.read_text(errors="ignore") for p in run.rglob("*") if p.is_file())
            assert tok not in text                    # the worker token never reaches a run folder
    finally:
        for px in proxies:
            px.stop()
        for f in sparks + pods:
            f.stop()


# ------------------------------------------------------------------ tools: assembler, setup, scrub
import e5_setup  # noqa: E402
import hv_sampler_assemble  # noqa: E402
import scrub_pod_hosts  # noqa: E402


def test_sampler_assembler_is_exploratory_and_outside_the_families(tmp_path):
    pair = {"a": "ra", "b": "rb", "rows": [
        {"node_type": "KSampler", "device_a": "rtx4090", "device_b": "rtx3090", "n": 20, "bitwise_equal_fraction": 0.0,
         "max_abs": {"min": 1e-3, "median": 2e-3, "max": 5e-3}, "rel_l2": {"min": 1e-4, "median": 2e-4, "max": 9e-4}}]}
    p = tmp_path / "ks-w2-rtx4090-vs-rtx3090.pair.json"
    p.write_text(json.dumps(pair))
    fz = tmp_path / "freeze.json"
    fz.write_text("{}")
    d = hv_sampler_assemble.build([p], fz)
    assert d["exploratory"] and d["split"] == "dev" and len(d["freeze_sha256"]) == 64
    (r,) = d["rows"]
    assert r["workflow"] == "W2" and r["rel_l2_max"] == 9e-4 and d["run_ids"] == ["ra", "rb"]
    with pytest.raises(SystemExit):
        hv_sampler_assemble.rows_from_pair(tmp_path / "w2.pair.json")


def test_e5_workers_file_and_token(tmp_path):
    tok = tmp_path / "e5.token"
    e5_setup.main(["token", "--out", str(tok)])
    assert oct(tok.stat().st_mode & 0o777) == "0o600" and len(tok.read_text()) >= 32
    pool = json.loads((Path(__file__).resolve().parents[2] / "docs/ops/2026-12-01-gaps/e5/pool_e5.json").read_text())
    addrs = {p["id"]: ({"url": "http://10.0.0.3:47130", "handoff": "10.0.0.3:47103"} if p["kind"] == "spark"
                       else {"pod_id": "podabc123", "host": "203.0.113.7", "proxy_port": 40001, "handoff_port": 40002})
             for p in pool["providers"]}
    (tmp_path / "addrs.json").write_text(json.dumps(addrs))
    out = tmp_path / "workers.json"
    e5_setup.main(["workers", "--pool", str((Path(__file__).resolve().parents[2] / "docs/ops/2026-12-01-gaps/e5/pool_e5.json")),
                   "--addrs", str(tmp_path / "addrs.json"), "--token-file", str(tok), "--out", str(out)])
    assert oct(out.stat().st_mode & 0o777) == "0o600"
    w = {x["id"]: x for x in json.loads(out.read_text())["workers"]}
    t = tok.read_text().strip()
    assert w["spark1"]["public"] is False and w["spark1"]["net"] == "sparks"
    assert w["rtx4090"]["url"].endswith(f"/t/{t}") and w["rtx4090"]["handoff"] == f"https://podabc123-47103.proxy.runpod.net/t/{t}"
    assert "public" not in w["rtx4090"]            # pods keep the default: peers push to them directly
    assert handoff.parse_endpoint(w["rtx4090"]["handoff"]).chunked
    out2 = tmp_path / "workers_tcp.json"
    e5_setup.main(["workers", "--pool", str((Path(__file__).resolve().parents[2] / "docs/ops/2026-12-01-gaps/e5/pool_e5.json")),
                   "--addrs", str(tmp_path / "addrs.json"), "--token-file", str(tok), "--out", str(out2), "--transport", "tcp"])
    w2 = {x["id"]: x for x in json.loads(out2.read_text())["workers"]}
    assert w2["rtx4090"]["handoff"] == f"http://203.0.113.7:40002/t/{t}"


def test_scrub_pod_hosts(tmp_path):
    run = tmp_path / "run"
    run.mkdir()
    tok = "ab" * 24
    (run / "events.jsonl").write_text(json.dumps({"to": f"8.8.4.4:40002/t/{tok}", "lan": "10.9.8.7:47103",
                                                  "proxy": "abcdefghij12-8000.proxy.runpod.net", "v": "2.14.1"}) + "\n")
    assert scrub_pod_hosts.main(["--check", str(run)]) == 1
    scrub_pod_hosts.main([str(run)])
    s = (run / "events.jsonl").read_text()
    assert tok not in s and "8.8.4.4" not in s and "abcdefghij12" not in s
    assert "10.9.8.7" in s and "2.14.1" in s     # private addresses are sanitize_runs.py's job; numbers stay
    assert scrub_pod_hosts.main(["--check", str(run)]) == 0


# ------------------------------------------------------------------ E5 over a proxy (RunPod HTTPS proxy stand-in)
import http.client  # noqa: E402
import threading  # noqa: E402
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer  # noqa: E402

from daps.model import Links  # noqa: E402
import linkprobe  # noqa: E402


class LimitProxy:
    """Reverse proxy that behaves like the RunPod proxy's limits: a request body over ``limit`` gets 413, a response
    body over ``limit`` gets 502. Records the largest bodies it carried."""

    def __init__(self, target: tuple[str, int], limit: int):
        outer = self
        self.limit, self.max_req, self.max_resp, self.requests = limit, 0, 0, 0

        class H(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def log_message(self, *a):
                pass

            def _go(self, method):
                n = int(self.headers.get("Content-Length", "0") or 0)
                body = self.rfile.read(n) if n else None
                outer.requests += 1
                if n > outer.limit:
                    return self._send(413, b"request entity too large")
                outer.max_req = max(outer.max_req, n)
                c = http.client.HTTPConnection(*target, timeout=30)
                hdr = {k: v for k, v in self.headers.items() if k.lower() in ("range", "content-length", "content-type")}
                c.request(method, self.path, body=body, headers=hdr)
                r = c.getresponse()
                data = r.read()
                extra = {k: v for k, v in r.getheaders() if k.lower() in ("content-range", "content-type")}
                c.close()
                if len(data) > outer.limit:
                    return self._send(502, b"upstream response too large")
                outer.max_resp = max(outer.max_resp, len(data))
                self._send(r.status, data, extra)

            def _send(self, st, data, extra=None):
                self.send_response(st)
                for k, v in (extra or {}).items():
                    self.send_header(k, v)
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            def do_GET(self):
                self._go("GET")

            def do_PUT(self):
                self._go("PUT")

            def do_POST(self):
                self._go("POST")

        self.httpd = ThreadingHTTPServer(("127.0.0.1", 0), H)
        self.url = "http://127.0.0.1:%d" % self.httpd.server_address[1]
        threading.Thread(target=self.httpd.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True).start()

    def stop(self):
        self.httpd.shutdown()
        self.httpd.server_close()


def _big_handoff(job="jobP", hid="n9=>s3", mb=3):
    return handoff.encode(job, hid, "IMAGE", torch.rand(1, 512, 512 * mb // 3 * 1, 3))   # about mb MB of float32


def test_endpoint_forms():
    e = handoff.parse_endpoint("https://abcdefghij12-47103.proxy.runpod.net/t/" + "a" * 32)
    assert (e.scheme, e.port, e.chunked) == ("https", 443, True) and e.prefix == "/t/" + "a" * 32
    assert isinstance(e.conn(5), http.client.HTTPSConnection)
    e = handoff.parse_endpoint("10.0.0.1:47103")
    assert (e.scheme, e.chunked, e.prefix) == ("", False, "") and type(e.conn(5)) is http.client.HTTPConnection
    assert handoff.parse_endpoint("http://127.0.0.1:8080/t/x").port == 8080


def test_chunked_handoff_through_a_limited_proxy(tmp_path, monkeypatch):
    tok = secrets.token_hex(16)
    srv = handoff.Server(handoff.Store(tmp_path / "in"), "127.0.0.1", 0, outbox=handoff.Store(tmp_path / "out"), token=tok)
    px = LimitProxy(srv.start(), limit=1 << 20)                       # 1 MB per request, as a stand-in
    try:
        h = _big_handoff()
        assert len(h.data) > 2 * (1 << 20)
        ep = f"{px.url}/t/{tok}"
        with pytest.raises(handoff.HandoffRejected, match="413"):
            handoff.push(ep, h, chunk_bytes=len(h.data) + 1)          # one request: the proxy refuses it
        monkeypatch.setenv("DAPS_HANDOFF_CHUNK_MB", "0.5")
        handoff.push(ep, h)                                           # URL form: chunked by default
        assert handoff.Store(tmp_path / "in").get(h.job_id, h.handoff_id, 1) == h.data
        assert px.max_req <= 1 << 19
        handoff.Store(tmp_path / "out").put(h.job_id, h.handoff_id, h.data)
        assert handoff.fetch(ep, h.job_id, h.handoff_id) == h.data     # Range chunks
        assert px.max_resp <= 1 << 19
        bad = handoff.Handoff(h.job_id, h.handoff_id, "", h.digest, h.data[:-1] + bytes([h.data[-1] ^ 1]))
        with pytest.raises(handoff.HandoffRejected):
            handoff.push(ep, bad)                                     # assembled whole is checked (sha256/decode)
    finally:
        px.stop()
        srv.stop()


def test_probe_paths_need_the_token_and_probe_http_writes_links(tmp_path, monkeypatch):
    monkeypatch.setenv("DAPS_HANDOFF_CHUNK_MB", "0.5")             # below the stand-in proxy's 1 MB limit
    tok = secrets.token_hex(16)
    srv = handoff.Server(handoff.Store(tmp_path / "in"), "127.0.0.1", 0, token=tok)
    host, port = srv.start()
    px = LimitProxy((host, port), limit=1 << 20)
    try:
        c = http.client.HTTPConnection(host, port, timeout=10)
        c.request("GET", "/probe/ping")
        assert c.getresponse().status == 403
        c.close()
        tf = tmp_path / "tok"
        tf.write_text(tok)
        out = tmp_path / "links.json"
        assert linkprobe.main(["probe-http", "--a", "spark4", "--b", "rtx4090", "--target", px.url,
                               "--token-file", str(tf), "--sizes-mb", "1,50", "--reps", "2", "--out", str(out)]) == 0
        d = json.loads(out.read_text())["pairs"]["spark4|rtx4090"]
        assert d["rtt_kind"] == "http_request" and d["goodput"]["50MB"]["up_mbps"]["median"] > 0
        assert px.max_req <= d["chunk_bytes"] and px.max_resp <= d["chunk_bytes"]
        mbps, rtt = Links.from_measured(out).rate_rtt("spark4", "rtx4090")   # usable as policy D's link term
        assert mbps > 0 and rtt > 0
        with pytest.raises(SystemExit):
            linkprobe.main(["probe-http", "--a", "x", "--b", "y", "--target", f"{px.url}/t/{tok}",
                            "--token-file", str(tf), "--out", str(out)])
    finally:
        px.stop()
        srv.stop()


def test_relay_and_chunks_through_proxied_pods(tmp_path, monkeypatch):
    """Pods addressed only through a limiting proxy (URL form); Sparks private: the job finishes, every request the
    proxies carried stayed under the limit, and the pods' hand-offs to the Sparks were relayed."""
    monkeypatch.setenv("DAPS_HANDOFF_CHUNK_MB", "0.0625")             # 64 KB parts with the fake (small) tensors
    prov = synth.pool(SPEC + VERIFIERS)
    tok = secrets.token_hex(16)
    fakes, workers, stops = {}, [], []
    for p in prov:
        pod = p.id.startswith("p")
        f = FakeComfy(tmp_path / p.id, token=tok if pod else None)
        fakes[p.id] = f
        if pod:
            hp = LimitProxy(tuple(f.handoff.addr), limit=128 << 10)
            wpx = WorkerProxy(f.url, "127.0.0.1", 0, token=tok)
            wp = LimitProxy(tuple(wpx.httpd.server_address[:2]), limit=128 << 10)
            wpx.start()
            stops += [hp, wp, wpx]
            workers.append(Worker(p, f"{wp.url}/t/{tok}", f"{hp.url}/t/{tok}"))
        else:
            workers.append(Worker(p, f.url, f.handoff_ep, public=p.id.startswith("v"), net="sparks"))
    try:
        relayed = 0
        for wid in ("W3", "W2"):
            log = tmp_path / f"ev-{wid}.jsonl"
            co = Coordinator(workers, policies.get("D"), synth.state("home100m40ms", prov), log=EventLog(log),
                             poll_s=0.005, job_timeout_s=60)
            rec = co.run_job(f"job-{wid}", workloads.instantiate(wid, ["a", "b", "c", "d"], 3, f"job-{wid}"), wid)
            assert rec.status == "done", [(s, r.state, r.error) for s, r in rec.subs.items()]
            relayed += sum(1 for x in log.read_text().splitlines() if json.loads(x).get("relay"))
        assert relayed > 0
        assert all(s.max_req <= s.limit and s.max_resp <= s.limit for s in stops if isinstance(s, LimitProxy))
    finally:
        for s in stops:
            s.stop()
        for f in fakes.values():
            f.stop()


def test_comfyclient_sends_a_named_user_agent(tmp_path):
    """The RunPod proxy refuses urllib's default User-Agent (Cloudflare 1010); ComfyClient must send its own."""
    seen = []

    class H(BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def do_GET(self):
            seen.append(self.headers.get("User-Agent", ""))
            body = b'{"ok": true}'
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

    srv = ThreadingHTTPServer(("127.0.0.1", 0), H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    try:
        ComfyClient("http://127.0.0.1:%d" % srv.server_address[1])._req("GET", "/system_stats")
        assert seen and not seen[0].startswith("Python-urllib") and seen[0].startswith("daps-")
    finally:
        srv.shutdown()
        srv.server_close()


def test_scrub_pod_hosts_private_mode(tmp_path):
    run = tmp_path / "run"
    run.mkdir()
    f = run / "events.jsonl"
    f.write_text('{"url": "http://100.65.3.4:47130", "h": "abcdefghij12.runpod.internal", "a": "10.9.8.7", "l": "127.0.0.1"}\n')
    assert scrub_pod_hosts.main(["--check", str(run)]) == 0                  # default mode leaves private addresses
    assert scrub_pod_hosts.main(["--check", "--private", str(run)]) == 1
    assert scrub_pod_hosts.main(["--private", str(run)]) == 0
    s = f.read_text()
    assert "100.65" not in s and "10.9.8.7" not in s and "runpod.internal" in s and "abcdefghij12" not in s
    assert "127.0.0.1" in s                                                   # loopback kept
    assert scrub_pod_hosts.main(["--check", "--private", str(run)]) == 0

