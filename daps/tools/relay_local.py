#!/usr/bin/env python3
"""A loopback stand-in for the relay pod (H2b, runbook 8.4): GET and PUT of files under ``/up/<path>``.

``gpu_pass.sh`` fetches its code bundle from ``$RELAY/up/daps-ws.tgz`` and puts its logs and results to
``$RELAY/up/...``. When the pass is driven over SSH there is no relay pod: this server runs on the pod itself,
on 127.0.0.1 only, and the files are copied in and out with ``runpod_ctl.py put`` and ``fetch``.

    python3 relay_local.py --dir /work/relay --port 8000      # then RELAY=http://127.0.0.1:8000

With ``--token T --bind 0.0.0.0`` it is the pass's relay on the lead pod, reached through RunPod's HTTPS proxy as
``https://<pod>-8000.proxy.runpod.net/T`` (port 8000 exposed as http); every path must start with ``/T/up/``.
"""
from __future__ import annotations

import argparse
import http.server
import shutil
from pathlib import Path


def handler(root: Path, token: str = ""):
    pre = f"/{token}/up/" if token else "/up/"

    class H(http.server.BaseHTTPRequestHandler):
        def _path(self) -> Path | None:
            if not self.path.startswith(pre):
                return None
            p = (root / self.path[len(pre):].split("?", 1)[0]).resolve()
            return p if root in p.parents else None

        def do_GET(self):  # noqa: N802
            p = self._path()
            if p is None or not p.is_file():
                self.send_error(404)
                return
            self.send_response(200)
            self.send_header("Content-Length", str(p.stat().st_size))
            self.end_headers()
            with p.open("rb") as f:
                shutil.copyfileobj(f, self.wfile)

        def do_PUT(self):  # noqa: N802
            p = self._path()
            if p is None:
                self.send_error(400)
                return
            p.parent.mkdir(parents=True, exist_ok=True)
            n = int(self.headers.get("Content-Length", "0"))
            with p.open("wb") as f:
                while n > 0:
                    b = self.rfile.read(min(n, 1 << 20))
                    if not b:
                        break
                    f.write(b)
                    n -= len(b)
            self.send_response(201)
            self.end_headers()

        def log_message(self, *a):  # quiet
            pass
    return H


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--dir", type=Path, required=True)
    ap.add_argument("--port", type=int, default=8000)
    ap.add_argument("--bind", default="127.0.0.1")
    ap.add_argument("--token", default="", help="required path prefix /<token>/up/ (when bound beyond loopback)")
    a = ap.parse_args()
    root = a.dir.resolve()
    (root).mkdir(parents=True, exist_ok=True)
    if a.bind != "127.0.0.1" and len(a.token) < 32:
        raise SystemExit("a relay reachable from outside needs a token of at least 32 characters")
    http.server.ThreadingHTTPServer((a.bind, a.port), handler(root, a.token)).serve_forever()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
