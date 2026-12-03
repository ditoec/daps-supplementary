"""Minimal client of the ComfyUI HTTP API used by the coordinator (runbook §1).

Endpoints at the pinned commit: ``POST /prompt`` (queue a workflow), ``GET /history/<id>``
(outputs of a finished prompt), ``GET /view`` (an output file), ``POST /free`` (unload models,
free memory), ``GET /system_stats`` (device memory), ``POST /interrupt`` (stop the running prompt).
Worker URLs come from the run configuration, never from a file in this repository.
"""
from __future__ import annotations

import json
import time
import urllib.parse
import urllib.request
import uuid


class ComfyError(RuntimeError):
    pass


USER_AGENT = "daps-coordinator/1.0"


class ComfyClient:
    def __init__(self, base_url: str, timeout_s: float = 30.0):
        self.base = base_url.rstrip("/")
        self.timeout = timeout_s
        self.client_id = uuid.uuid4().hex

    def _req(self, method: str, path: str, body: dict | None = None):
        data = None if body is None else json.dumps(body).encode()
        # A named User-Agent: the RunPod HTTPS proxy (Cloudflare) refuses urllib's default "Python-urllib/x.y" with
        # HTTP 403 "error code: 1010" (gap E5, 2026-12-01); the cluster workers do not look at the header.
        headers = {"User-Agent": USER_AGENT, **({"Content-Type": "application/json"} if data else {})}
        r = urllib.request.Request(self.base + path, data=data, method=method, headers=headers)
        try:
            with urllib.request.urlopen(r, timeout=self.timeout) as resp:
                raw = resp.read()
        except urllib.error.HTTPError as e:
            raise ComfyError(f"{method} {path}: HTTP {e.code}: {e.read()[:2000].decode(errors='replace')}") from e
        ctype = resp.headers.get("Content-Type", "")
        return json.loads(raw) if raw and "json" in ctype else raw

    def submit(self, workflow: dict) -> str:
        r = self._req("POST", "/prompt", {"prompt": workflow, "client_id": self.client_id})
        if not isinstance(r, dict) or "prompt_id" not in r:
            raise ComfyError(f"prompt refused: {r}")
        if r.get("node_errors"):
            raise ComfyError(f"node errors: {r['node_errors']}")
        return r["prompt_id"]

    def history(self, prompt_id: str) -> dict | None:
        r = self._req("GET", f"/history/{prompt_id}")
        return r.get(prompt_id) if isinstance(r, dict) else None

    def wait(self, prompt_id: str, timeout_s: float = 3600, poll_s: float = 0.2) -> dict:
        end = time.monotonic() + timeout_s
        while time.monotonic() < end:
            h = self.history(prompt_id)
            if h and h.get("status", {}).get("completed") is not None:
                return h
            if h and h.get("status", {}).get("status_str") == "error":
                return h
            time.sleep(poll_s)
        raise TimeoutError(f"prompt {prompt_id} not finished after {timeout_s} s")

    def view(self, filename: str, subfolder: str = "", type_: str = "output") -> bytes:
        q = urllib.parse.urlencode({"filename": filename, "subfolder": subfolder, "type": type_})
        return self._req("GET", f"/view?{q}")

    def free(self, unload_models: bool = True, free_memory: bool = True) -> None:
        self._req("POST", "/free", {"unload_models": unload_models, "free_memory": free_memory})

    def interrupt(self) -> None:
        self._req("POST", "/interrupt", {})

    def system_stats(self) -> dict:
        return self._req("GET", "/system_stats")

    @staticmethod
    def ok(h: dict) -> bool:
        s = h.get("status", {})
        return s.get("status_str") == "success" and s.get("completed", False)

    @staticmethod
    def output_images(h: dict) -> list[dict]:
        return [img for out in h.get("outputs", {}).values() for img in out.get("images", [])]

    @staticmethod
    def handoff_digests(h: dict) -> dict[str, str]:
        return {d["handoff_id"]: d["digest"] for out in h.get("outputs", {}).values()
                for d in out.get("daps_handoff", [])}

    @staticmethod
    def trajectory_roots(h: dict, workflow: dict) -> dict[str, str]:
        """KSamplerTrajectory roots are not UI outputs at the pinned node; the coordinator reads
        them from the worker's trajectory files instead. Kept as a hook for that reader."""
        return {}
