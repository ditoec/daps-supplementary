#!/usr/bin/env python3
"""H2b lead driver (runbook 8.4), run on the lead pod by ``h2b_boot.sh`` once its own worker is ready. It follows
``daps/experiments/configs/prereg_wpD_h2b.md`` (committed and hashed before the pods were created) step by step,
with no operator in the loop:

1. wait for the four workers' addresses (``h2b/addr-p1..p4`` on the relay); fewer than four after 45 min: abort;
2. pilot on dev prompts: P0 one request at a time (latency bound = 3 x median), P1 at a saturating rate
   (P1 throughput; load rates 0.7x and 1.0x);
3. go/no-go: mean model loads per request in the P1 pilot cells (from the workers' ComfyUI logs); below 1.0 for
   both workflows: stop and report (the condition H2b is about does not occur);
4. addendum ``freeze_wpD_h2b.json`` (rules, pilot numbers, grids, files and their sha256), hashed, put on the relay;
5. main grid (test prompts) in a seeded random order, then the confirmatory block (confirmatory prompts), each cell
   only if the pod's remaining lifetime covers its estimated duration plus a 15-minute reserve for packing;
6. ``h2b/DONE`` on the relay: every pod packs its run folders and removes itself.

Status after every step: ``h2b/status.json`` on the relay.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import random
import statistics
import subprocess
import sys
import time
from pathlib import Path

WS = Path(os.environ["DAPS_WS"])
RUNS = Path(os.environ["DAPS_RUNS"])
PY = os.environ.get("PY", sys.executable)
sys.path.insert(0, str(WS / "daps" / "tools"))
import h2b  # noqa: E402

LABELS = os.environ.get("H2B_LABELS", "p1 p2 p3 p4").split()   # deviation 2026-12-02: p1-p3 (no fourth RTX 4090 with global networking; budget)
CFG = WS / "artifact" / "experiments" / "configs"
PROFILES = WS / "daps" / "docs" / "ops" / "2026-12-02-h2-ext" / "profiles_h2_c12.json"
VERIF = WS / "daps" / "docs" / "ops" / "2026-12-01-wpD3" / "verification_wpD3.json"
PREREG = WS / "daps" / "experiments" / "configs" / "prereg_wpD_h2b.md"
SEED = 20261204
T0 = time.time()
LIFETIME_S = float(os.environ.get("LIFETIME_MIN", "190")) * 60
BOOT_S = float(os.environ.get("H2B_BOOT_ELAPSED_S", "0"))
RESERVE_S = 15 * 60


def sha(p: Path) -> str:
    return hashlib.sha256(p.read_bytes()).hexdigest()


class RelayIO:
    """The relay's h2b/ files: a local folder (relay on this pod) or the HTTP relay (a separate relay pod).
    RunPod's HTTPS proxy refuses Python's default user agent (403, tested 2026-12-02), so requests send another one."""

    UA = {"User-Agent": "Mozilla/5.0 (daps-h2b-lead)"}

    def __init__(self, local: Path | None = None, url: str | None = None):
        self.local, self.url = local, url.rstrip("/") if url else None
        if local:
            local.mkdir(parents=True, exist_ok=True)

    def read(self, name: str) -> str | None:
        if self.local:
            f = self.local / name
            return f.read_text() if f.exists() else None
        import urllib.error
        import urllib.request
        try:
            with urllib.request.urlopen(urllib.request.Request(f"{self.url}/up/h2b/{name}", headers=self.UA),
                                        timeout=30) as r:
                return r.read().decode()
        except (urllib.error.URLError, TimeoutError, OSError):
            return None

    def write(self, name: str, data: bytes) -> None:
        if self.local:
            (self.local / name).write_bytes(data)
            return
        import urllib.request
        for i in range(6):
            try:
                req = urllib.request.Request(f"{self.url}/up/h2b/{name}", data=data, method="PUT", headers=self.UA)
                urllib.request.urlopen(req, timeout=120).read()
                return
            except OSError:
                time.sleep(5 * (i + 1))


class Lead:
    def __init__(self, io: RelayIO, out: Path):
        self.r, self.out = io, out
        self.status: dict = {"started_utc": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()), "steps": []}
        # gpu_pass.sh counts its lifetime from its own start, passed by h2b_boot.sh as H2B_T0 (epoch seconds);
        # /proc/uptime inside a container is the HOST's uptime
        self.pod_start = float(os.environ.get("H2B_T0") or T0)

    def left_s(self) -> float:
        return LIFETIME_S - (time.time() - self.pod_start)

    def step(self, name: str, **kw):
        e = {"t": time.strftime("%H:%M:%S", time.gmtime()), "step": name, "left_min": round(self.left_s() / 60, 1), **kw}
        self.status["steps"].append(e)
        print(json.dumps(e), flush=True)
        self.r.write("status.json", json.dumps(self.status, indent=1).encode())

    def put(self, p: Path, name: str | None = None):
        self.r.write(name or p.name, p.read_bytes())

    def done(self, why: str):
        self.status["end"] = why
        self.step("done", why=why)
        for f in self.out.glob("*.log"):
            self.put(f, f"lead-{f.name}")
        self.r.write("DONE", (why + "\n").encode())

    # ------------------------------------------------------------------ workers
    def addrs(self, timeout_s: float = 45 * 60) -> dict:
        while True:
            got = {lb: t.split() for lb in LABELS if (t := self.r.read(f"addr-{lb}"))}
            if len(got) == len(LABELS):
                return got
            if time.time() - T0 > timeout_s:
                return got
            time.sleep(15)

    def reach(self, timeout_s: float = 6 * 60) -> dict:
        """Every worker's TCP check of every peer's ports 47130, 47103 and 47110 (``h2b/reach-<label>``: "ok" or
        the failures). The extension pinged and probed every pair before any run; the 2026-12-02 attempt did not
        and lost its pilot to unreachable workers."""
        end = time.time() + timeout_s
        while True:
            got = {lb: t.strip() for lb in LABELS if (t := self.r.read(f"reach-{lb}"))}
            if len(got) == len(LABELS) or time.time() > end:
                return got
            time.sleep(10)

    def reuse(self, wfile: Path) -> int:
        """Run named cells of an addendum that is already frozen (no pilot): the operator puts the addendum and its
        grids on the relay as reuse-freeze_wpD_h2b.json, reuse-grid_h2b_main.json and reuse-grid_h2b_confirm.json;
        H2B_REUSE_SHA256 must match the addendum, and each grid must match its sha256 in the addendum. H2B_ONLY
        names the cells (comma-separated). Used on 2026-12-02 to add the W2 P1 load-(b) cell that the time
        estimate had skipped, with the same bound, rate, trace seed and prompts as its D counterpart."""
        names = {"freeze_wpD_h2b.json": None, "grid_h2b_main.json": None, "grid_h2b_confirm.json": None}
        for n in names:
            t = self.r.read("reuse-" + n)
            if t is None:
                self.done(f"abort: reuse-{n} missing on the relay")
                return 1
            (self.out / n).write_bytes(t.encode())     # exact bytes: the sha256 checks below depend on them
        fz, gm, gc = self.out / "freeze_wpD_h2b.json", self.out / "grid_h2b_main.json", self.out / "grid_h2b_confirm.json"
        add = json.loads(fz.read_text())
        if sha(fz) != os.environ["H2B_REUSE_SHA256"] or sha(gm) != add["grids"]["main"]["sha256"] \
                or sha(gc) != add["grids"]["confirm"]["sha256"]:
            self.done("abort: reused addendum or grids do not match their sha256")
            return 1
        self.step("addendum reused", sha256=sha(fz))
        only = [x.strip() for x in os.environ.get("H2B_ONLY", "").split(",") if x.strip()]
        test, conf = CFG / "prompts_test.txt", CFG / "prompts_confirm200.txt"
        plan = [(gm, c, test) for c in json.loads(gm.read_text())["cells"] if c["name"] in only] + \
               [(gc, c, conf) for c in json.loads(gc.read_text())["cells"] if c["name"] in only]
        for g, c, pr in plan:
            if self.left_s() - RESERVE_S < self.est_s(c, add["pilot"]):
                self.step("skipped (time)", cell=c["name"])
                continue
            down = self.healthy(wfile)
            if down:
                self.done(f"abort: workers down before {c['name']}: {down}")
                return 1
            d = self.run_cell(g, c["name"], pr, wfile, fz)
            s = json.loads((d / "summary.json").read_text()) if d and (d / "summary.json").exists() else None
            self.step("cell", cell=c["name"], ok=s is not None,
                      n_done=s and s["n_done"], median=s and s["latency_median_s"], within=s and s.get("served_within_bound"))
        self.done("complete (reused addendum)")
        return 0

    @staticmethod
    def healthy(wfile: Path) -> list[str]:
        """Workers whose proxy does not accept a TCP connection (the 2026-12-02 run lost a worker to its memory
        limit before the grid and kept dispatching to it). Returns the ids that are down."""
        import socket
        down = []
        for w in json.loads(wfile.read_text())["workers"]:
            host, port = w["url"].split("//", 1)[1].split("/", 1)[0].rsplit(":", 1)
            ok = False
            for _ in range(3):
                try:
                    with socket.create_connection((host, int(port)), timeout=5):
                        ok = True
                        break
                except OSError:
                    time.sleep(2)
            if not ok:
                down.append(w["id"])
        return down

    def workers_file(self, addrs: dict, card: str, cap: float) -> Path:
        w = [{"id": lb, "owner": f"o{lb}", "device": card, "mem_cap_gb": cap, "url": f"http://{a[0]}:47130",
              "handoff": f"{a[0]}:47103", "shaped": {h2b.LINK: f"{a[0]}:47110"}} for lb, a in addrs.items()]
        p = Path("/work/workers.local.json")
        p.write_text(json.dumps({"workers": w, "verifier": {"id": "vfy", "owner": "ov", "device": "spark"}}, indent=1))
        return p

    def loads(self) -> int:
        n = 0
        for lb in LABELS:
            t = self.r.read(f"loads-{lb}")
            if t:
                n += int(t.split()[1])
        return n

    # ------------------------------------------------------------------ cells
    def run_cell(self, grid: Path, name: str, prompts: Path, wfile: Path, freeze: Path | None) -> Path | None:
        cmd = [PY, str(WS / "daps" / "tools" / "testbed_run.py"), "--grid", str(grid), "--workers", str(wfile),
               "--profiles", str(PROFILES), "--verification", str(VERIF), "--prompts", str(prompts), "--wp", "wpD7",
               "--cap", str(h2b.CAP), "--only", name, "--job-timeout-s", "900"]
        if freeze:
            cmd += ["--freeze", str(freeze)]
        with (self.out / f"coord-{name}.log").open("w") as log:
            rc = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=log, text=True, env=dict(os.environ))
        (self.out / f"coord-{name}.stdout").write_text(rc.stdout)
        try:
            runs = json.loads(rc.stdout.strip().splitlines()[-1])["runs"]
            return RUNS / runs[0]
        except Exception:  # noqa: BLE001
            return None

    @staticmethod
    def est_s(c: dict, pilot: dict) -> float:
        p = pilot["workflows"][c["workflow"]]
        if "arrival_rate" in c:
            return c["reps"] / c["arrival_rate"] + 2 * p["latency_bound_s"] + 60
        return c["reps"] * p["p0_median_s"] * 1.5 + 60

    def run(self) -> int:
        card, cap = os.environ.get("CARD", "rtx4090"), float(h2b.CAP)
        self.step("waiting for workers")
        addrs = self.addrs()
        self.step("workers", n=len(addrs), ram_limit_gb={lb: a[1] for lb, a in addrs.items()})
        if len(addrs) < len(LABELS):
            self.done(f"abort: only {len(addrs)} of {len(LABELS)} workers reported within 45 min")
            return 1
        rch = self.reach()
        bad = {lb: v for lb, v in rch.items() if v != "ok"}
        missing = [lb for lb in LABELS if lb not in rch]
        self.step("reachability", reach=rch)
        if bad or missing:
            self.done(f"abort: workers cannot reach each other: {bad} missing {missing}")
            return 1
        if os.environ.get("H2B_STOP_AFTER") == "reach":     # network smoke test: nothing after the reachability gate
            self.done("smoke test: all workers reach each other")
            return 0
        wfile = self.workers_file(addrs, card, cap)
        if os.environ.get("H2B_REUSE_SHA256"):
            return self.reuse(wfile)
        # ---------------------------------------------------------- pilot (dev prompts)
        pg = self.out / "pilot_grid.json"
        pg.write_text(json.dumps(h2b.pilot_grid(), indent=1))
        dev = CFG / "prompts_dev.txt"
        pruns, loads_per_req = [], {}
        for c in h2b.pilot_grid()["cells"]:
            before = self.loads()
            d = self.run_cell(pg, c["name"], dev, wfile, None)
            time.sleep(45)          # two load reports from every worker
            after = self.loads()
            s = json.loads((d / "summary.json").read_text()) if d and (d / "summary.json").exists() else None
            ok = s is not None and s["n_done"] >= max(1, s["n"] // 2)   # most measured requests done
            self.step("pilot cell", cell=c["name"], ok=ok, loads=after - before)
            if not ok:
                self.done(f"abort: pilot cell {c['name']} failed (see lead-coord-{c['name']}.log)")
                return 1
            pruns.append(d)
            if c["policy"] == "P1":
                loads_per_req[c["workflow"]] = round((after - before) / c["reps"], 3)
        pilot = h2b.pilot_numbers(pruns)
        pilot["loads_per_request_p1"] = loads_per_req
        (self.out / "pilot_numbers.json").write_text(json.dumps(pilot, indent=1))
        self.put(self.out / "pilot_numbers.json")
        self.step("pilot numbers", pilot=pilot)
        go = any(v >= 1.0 for v in loads_per_req.values())
        if not go:
            self.done("no-go: P1 reloaded fewer than one model per request for both workflows")
            return 0
        # ---------------------------------------------------------- addendum
        main_g, conf_g = h2b.grids(pilot)
        gm, gc = self.out / "grid_h2b_main.json", self.out / "grid_h2b_confirm.json"
        gm.write_text(json.dumps(main_g, indent=1) + "\n")
        gc.write_text(json.dumps(conf_g, indent=1) + "\n")
        test, conf = CFG / "prompts_test.txt", CFG / "prompts_confirm200.txt"
        add = {"schema": "daps.freeze_addendum/v1", "addendum": "H2b", "created_utc": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
               "prereg": {"file": "daps/experiments/configs/prereg_wpD_h2b.md", "sha256": sha(PREREG)},
               "deployed_commits": (WS / "DEPLOYED_COMMITS").read_text().split() if (WS / "DEPLOYED_COMMITS").exists() else None,
               "hypothesis": "H2b: at load (b), for W2 and W4, D serves at least 10 percentage points more requests "
                             "within the latency bound than P1, or cuts median latency by at least 10 % against P1",
               "pool": {"workers": len(addrs), "device": card, "mem_cap_gb": cap, "link_profile": h2b.LINK,
                        "ram_limit_gb": {lb: a[1] for lb, a in addrs.items()}},
               "pilot": pilot, "grids": {"main": {"file": gm.name, "sha256": sha(gm)}, "confirm": {"file": gc.name, "sha256": sha(gc)}},
               "prompts": {"main": {"file": test.name, "sha256": sha(test)}, "confirm": {"file": conf.name, "sha256": sha(conf)}},
               "profiles": {"file": str(PROFILES.relative_to(WS)), "sha256": sha(PROFILES)},
               "verification": {"file": str(VERIF.relative_to(WS)), "sha256": sha(VERIF)},
               "order_seed": SEED, "reserve_min": RESERVE_S / 60,
               "deviations_from_prereg": [x for x in os.environ.get("H2B_DEVIATIONS", "").split("|") if x]}
        fz = self.out / "freeze_wpD_h2b.json"
        fz.write_text(json.dumps(add, indent=1) + "\n")
        (self.out / "freeze_wpD_h2b.sha256.json").write_text(json.dumps({"freeze_wpD_h2b.json": sha(fz)}) + "\n")
        for f in (fz, self.out / "freeze_wpD_h2b.sha256.json", gm, gc):
            self.put(f)
        self.step("addendum frozen", sha256=sha(fz))
        # ---------------------------------------------------------- main grid, then confirmatory block
        cells = list(main_g["cells"])
        random.Random(SEED).shuffle(cells)
        if os.environ.get("H2B_ORDER") == "b-first":
            # budget-limited pass (decided before any data): the load-(b) cells that decide H2b, then the
            # confirmatory block, then the secondary cells; each group keeps the seeded random order
            first = [c for c in cells if c["name"].endswith("-b")]
            rest = [c for c in cells if not c["name"].endswith("-b")]
            plan = [(gm, c, test) for c in first] + [(gc, c, conf) for c in conf_g["cells"]] + [(gm, c, test) for c in rest]
        else:
            plan = [(gm, c, test) for c in cells] + [(gc, c, conf) for c in conf_g["cells"]]
        add_order = [c["name"] for _, c, _ in plan]
        self.r.write("cell_order.json", json.dumps(add_order, indent=1).encode())
        skipped = []
        for g, c, pr in plan:
            need = self.est_s(c, pilot)
            if self.left_s() - RESERVE_S < need:
                skipped.append(c["name"])
                self.step("skipped (time)", cell=c["name"], need_min=round(need / 60, 1))
                continue
            down = self.healthy(wfile)
            if down:
                self.done(f"abort: workers down before {c['name']}: {down}")
                return 1
            d = self.run_cell(g, c["name"], pr, wfile, fz)
            s = json.loads((d / "summary.json").read_text()) if d and (d / "summary.json").exists() else None
            self.step("cell", cell=c["name"], ok=s is not None,
                      n_done=s and s["n_done"], median=s and s["latency_median_s"], within=s and s.get("served_within_bound"))
        self.done("complete" + (f"; skipped {skipped}" if skipped else ""))
        return 0


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--relay-dir", type=Path, default=None, help="relay on this pod: its folder")
    ap.add_argument("--relay-url", default=None, help="relay on a separate pod: https://<pod>-8000.proxy.runpod.net/<token>")
    ap.add_argument("--out", type=Path, required=True)
    a = ap.parse_args()
    lead = Lead(RelayIO(a.relay_dir / "h2b" if a.relay_dir else None, a.relay_url), a.out)
    try:
        return lead.run()
    except Exception as e:  # noqa: BLE001  (never leave the workers waiting)
        lead.done(f"abort: {type(e).__name__}: {e}")
        raise


if __name__ == "__main__":
    raise SystemExit(main())
