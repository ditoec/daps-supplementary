"""Worker-side allowlist guard (runbook §1: workers run only allowlisted nodes).

The coordinator checks every sub-workflow before dispatch, but a provider must not rely on the
coordinator: this small HTTP proxy runs next to the worker's ComfyUI, on an internal address, and
is the only address the coordinator is given. It forwards every request to the local ComfyUI,
except that a ``POST /prompt`` whose workflow contains a node outside the pinned allowlist (core
ComfyUI at 8b25bbc without the paid API nodes, ``KSamplerTrajectory``, ``comfyui_daps``) is refused
with HTTP 403 and never reaches ComfyUI.

    python -m daps.workerproxy --bind <internal-ip> --port 47130 --comfy http://127.0.0.1:8188
"""
from __future__ import annotations

import argparse
import hmac
import json
import threading
import urllib.error
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from . import netutil
from .rewrite import NotAllowlisted, check_allowlist


class _Proxy(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def _authorized(self) -> bool:
        """With a token (a worker reachable from outside the cluster, gap E5) every path must start with
        ``/t/<token>``; the prefix is stripped before the request is checked and forwarded."""
        token = getattr(self.server, "token", None)
        if not token:
            return True
        parts = self.path.split("/", 3)          # ["", "t", "<token>", rest]
        if len(parts) < 3 or parts[1] != "t" or not hmac.compare_digest(parts[2].split("?", 1)[0], token):
            self.send_response(403)
            self.send_header("Content-Length", "0")
            self.end_headers()
            return False
        rest = parts[3] if len(parts) > 3 else ""
        if "?" in parts[2]:
            rest = rest + "?" + parts[2].split("?", 1)[1]
        self.path = "/" + rest
        return True

    def _forward(self, method: str, body: bytes | None):
        url = self.server.comfy + self.path  # type: ignore[attr-defined]
        req = urllib.request.Request(url, data=body, method=method,
                                     headers={"Content-Type": self.headers.get("Content-Type", "application/json")})
        try:
            with urllib.request.urlopen(req, timeout=600) as r:
                data, status, ctype = r.read(), r.status, r.headers.get("Content-Type", "")
        except urllib.error.HTTPError as e:
            data, status, ctype = e.read(), e.code, e.headers.get("Content-Type", "")
        self.send_response(status)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def _refuse(self, msg: str):
        data = json.dumps({"error": {"type": "daps_not_allowlisted", "message": msg}}).encode()
        self.send_response(403)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):
        if self._authorized():
            self._forward("GET", None)

    def do_POST(self):
        n = int(self.headers.get("Content-Length", "0"))
        body = self.rfile.read(n) if n else b""
        if not self._authorized():
            return
        if self.path.split("?")[0].rstrip("/") == "/prompt":
            try:
                wf = json.loads(body).get("prompt", {})
                check_allowlist(wf)
            except NotAllowlisted as e:
                self._refuse(str(e))
                return
            except (ValueError, AttributeError) as e:
                self._refuse(f"unreadable prompt: {e}")
                return
        self._forward("POST", body)


class WorkerProxy:
    def __init__(self, comfy_url: str, bind: str, port: int, port_range: tuple[int, int] | None = None,
                 token: str | None = None):
        netutil.check_bind_address(bind)
        netutil.check_port(port, port_range)
        self.httpd = ThreadingHTTPServer((bind, port), _Proxy)
        self.httpd.comfy = comfy_url.rstrip("/")  # type: ignore[attr-defined]
        self.httpd.token = token  # type: ignore[attr-defined]
        self.addr = self.httpd.server_address[:2]

    def start(self) -> str:
        threading.Thread(target=self.httpd.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True).start()
        return f"http://{self.addr[0]}:{self.addr[1]}"

    def stop(self):
        self.httpd.shutdown()
        self.httpd.server_close()


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--bind", required=True)
    ap.add_argument("--port", type=int, required=True)
    ap.add_argument("--comfy", required=True, help="URL of the local ComfyUI (loopback)")
    a = ap.parse_args(argv)
    p = WorkerProxy(a.comfy, a.bind, a.port, netutil.DEFAULT_PORT_RANGE)
    print("worker proxy on port", p.addr[1], flush=True)
    p.httpd.serve_forever()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
