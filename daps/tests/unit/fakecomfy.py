"""A fake ComfyUI worker for coordinator tests: the HTTP API of the pinned commit (/prompt,
/history, /view, /free, /interrupt, /system_stats), FIFO execution in a thread, and fake node
implementations whose outputs are deterministic functions of the node class, its constants and
its inputs (so a split workflow gives the same bytes as the whole one). The DAPS nodes are the
real ``comfyui_daps`` code, so hand-offs, digests, pushes and rejections are exercised for real.
Nothing here is a model or a measurement."""
from __future__ import annotations

import hashlib
import json
import threading
import time
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import torch

from comfyui_daps import nodes as daps_nodes
from daps import handoff
from daps.dag import WEIGHT_TYPES
from daps.nodeschema import registry


class FakeModel:
    def __init__(self, tag):
        self.tag = tag


class Interrupted(Exception):
    pass


def _digest(v) -> str:
    h = hashlib.sha256()
    if isinstance(v, torch.Tensor):
        h.update(str(v.dtype).encode() + str(tuple(v.shape)).encode())
        h.update(v.detach().contiguous().view(-1).view(torch.uint8).numpy().tobytes())
    elif isinstance(v, FakeModel):
        h.update(v.tag.encode())
    elif isinstance(v, dict):
        for k in sorted(v):
            h.update(k.encode() + _digest(v[k]).encode())
    elif isinstance(v, (list, tuple)):
        for x in v:
            h.update(_digest(x).encode())
    else:
        h.update(json.dumps(v, sort_keys=True, default=str).encode())
    return h.hexdigest()


def _tensor(tag: str, shape):
    g = torch.Generator().manual_seed(int(hashlib.sha256(tag.encode()).hexdigest()[:15], 16))
    return torch.randn(*shape, generator=g)


def fake_outputs(class_type: str, consts: dict, inputs: dict):
    tag = class_type + json.dumps(consts, sort_keys=True) + _digest(inputs)
    outs = []
    for i, t in enumerate(registry()[class_type].outputs):
        ti = f"{tag}/{i}"
        if t in WEIGHT_TYPES:
            outs.append(FakeModel(ti))
        elif t == "LATENT":
            outs.append({"samples": _tensor(ti, (1, 4, 8, 8))})
        elif t == "IMAGE":
            outs.append(_tensor(ti, (1, 16, 16, 3)).clamp(-1, 1) * 0.5 + 0.5)
        elif t == "MASK":
            outs.append(_tensor(ti, (1, 16, 16)))
        elif t == "CONDITIONING":
            extra = {"pooled_output": _tensor(ti + "p", (1, 8))}
            if class_type.startswith("ControlNetApply"):
                extra["control"] = FakeModel(ti + "c")       # not transferable, as in ComfyUI
            outs.append([[_tensor(ti, (1, 4, 8)), extra]])
        else:
            outs.append(ti[:16])
    return tuple(outs)


class FakeComfy:
    def __init__(self, root: Path, node_sleep_s: float = 0.0, perturb: dict | None = None, token: str | None = None):
        self.root = Path(root)
        self.perturb = perturb or {}     # class_type -> constant added to its IMAGE/LATENT outputs (a "device")
        self.node_sleep_s = node_sleep_s
        self.queue: list = []
        self.history: dict = {}
        self.files: dict = {}
        self.calls: list = []
        self.cv = threading.Condition()
        self.interrupt = threading.Event()
        self.handoff = handoff.Server(handoff.Store(self.root / "in"), "127.0.0.1", 0,
                                      outbox=handoff.Store(self.root / "out"), token=token)
        self.handoff_ep = "%s:%d" % self.handoff.start() + (f"/t/{token}" if token else "")
        self.httpd = ThreadingHTTPServer(("127.0.0.1", 0), self._handler())
        self.url = "http://127.0.0.1:%d" % self.httpd.server_address[1]
        threading.Thread(target=self.httpd.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True).start()
        threading.Thread(target=self._worker, daemon=True).start()

    def stop(self):
        self.httpd.shutdown()
        self.handoff.stop()

    # -------------------------------------------------------------- execution
    def _worker(self):
        daps_nodes.ROOT_OVERRIDE.set(str(self.root))
        while True:
            with self.cv:
                while not self.queue:
                    self.cv.wait()
                pid, wf = self.queue.pop(0)
            self.interrupt.clear()
            try:
                outputs = self._execute(wf)
                self.history[pid] = {"status": {"status_str": "success", "completed": True, "messages": []},
                                     "outputs": outputs}
            except Exception as e:  # noqa: BLE001
                self.history[pid] = {"status": {"status_str": "error", "completed": False,
                                                "messages": [["execution_error", {"exception_type": type(e).__name__,
                                                                                  "exception_message": str(e)}]]},
                                     "outputs": {}}

    def _execute(self, wf):
        from daps.dag import DAG
        g = DAG.from_api(wf)
        vals, outputs = {}, {}
        for nid in g.topo_order():
            if self.interrupt.is_set():
                raise Interrupted("interrupted")
            if self.node_sleep_s:
                end = time.monotonic() + self.node_sleep_s
                while time.monotonic() < end:
                    if self.interrupt.is_set():
                        raise Interrupted("interrupted")
                    time.sleep(0.005)
            n = g.nodes[nid]
            ins = {k: vals[s][slot] for k, (s, slot) in n.links.items()}
            ct = n.class_type
            if ct in daps_nodes.NODE_CLASS_MAPPINGS:
                obj = daps_nodes.NODE_CLASS_MAPPINGS[ct]()
                res = getattr(obj, obj.FUNCTION)(**n.consts, **ins)
                if isinstance(res, dict):
                    outputs[nid] = res["ui"]
                    res = res["result"]
                vals[nid] = res
                continue
            vals[nid] = fake_outputs(ct, n.consts, ins)
            if ct in self.perturb:
                eps = self.perturb[ct]
                vals[nid] = tuple((v + eps) if isinstance(v, torch.Tensor) else
                                  ({**v, "samples": v["samples"] + eps} if isinstance(v, dict) and "samples" in v else v)
                                  for v in vals[nid])
            if ct == "SaveImage":
                data = ins["images"].contiguous().view(-1).view(torch.uint8).numpy().tobytes()
                fn = f"{n.consts.get('filename_prefix', 'img')}_{hashlib.sha256(data).hexdigest()[:12]}.bin"
                self.files[fn] = data
                outputs[nid] = {"images": [{"filename": fn, "subfolder": "", "type": "output"}]}
        return outputs

    # -------------------------------------------------------------- HTTP
    def _handler(self):
        fake = self

        class H(BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def _json(self, code, obj):
                data = json.dumps(obj).encode()
                self.send_response(code)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            def do_POST(self):
                n = int(self.headers.get("Content-Length", "0"))
                body = json.loads(self.rfile.read(n) or b"{}")
                fake.calls.append(("POST", self.path))
                if self.path == "/prompt":
                    wf = body["prompt"]
                    bad = {k: v["class_type"] for k, v in wf.items() if v["class_type"] not in registry()}
                    if bad:
                        return self._json(400, {"error": "invalid prompt", "node_errors": bad})
                    pid = uuid.uuid4().hex
                    with fake.cv:
                        fake.queue.append((pid, wf))
                        fake.cv.notify()
                    return self._json(200, {"prompt_id": pid, "number": 0, "node_errors": {}})
                if self.path == "/interrupt":
                    fake.interrupt.set()
                    return self._json(200, {})
                if self.path == "/free":
                    return self._json(200, {})
                self._json(404, {})

            def do_GET(self):
                fake.calls.append(("GET", self.path.split("?")[0]))
                if self.path.startswith("/history/"):
                    pid = self.path.split("/")[2]
                    return self._json(200, {pid: fake.history[pid]} if pid in fake.history else {})
                if self.path.startswith("/view"):
                    from urllib.parse import parse_qs, urlparse
                    fn = parse_qs(urlparse(self.path).query)["filename"][0]
                    data = fake.files[fn]
                    self.send_response(200)
                    self.send_header("Content-Type", "application/octet-stream")
                    self.send_header("Content-Length", str(len(data)))
                    self.end_headers()
                    self.wfile.write(data)
                    return
                if self.path == "/system_stats":
                    return self._json(200, {"devices": [{"name": "fake", "vram_total": 0, "vram_free": 0}]})
                self._json(404, {})

        return H
