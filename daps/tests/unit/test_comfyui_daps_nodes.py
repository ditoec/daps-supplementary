"""The custom nodes' Python logic on the CPU (no ComfyUI): send -> receive, rejection, memory cap."""
import types

import pytest
import torch

from comfyui_daps import nodes as N
from daps import handoff, memcap


@pytest.fixture
def hdir(tmp_path, monkeypatch):
    monkeypatch.setenv(N.ENV_DIR, str(tmp_path))
    return tmp_path


def test_send_then_recv_same_worker_store(hdir):
    lat = {"samples": torch.randn(1, 4, 8, 8)}
    out = N.DapsSend().send(lat, "job-1", "3.0=>b", "LATENT", "")
    dg = out["result"][0]
    assert out["ui"]["daps_handoff"][0]["digest"] == dg
    # the coordinator (or the hand-off server) moves outbox -> the receiver's inbox
    data = handoff.Store(hdir / "out").get("job-1", "3.0=>b")
    handoff.Store(hdir / "in").put("job-1", "3.0=>b", data)
    (v,) = N.DapsRecv().recv("job-1", "3.0=>b", "LATENT", expected_digest=dg, timeout_s=1)
    assert torch.equal(v["samples"], lat["samples"])


def test_recv_rejects_corrupted_and_replayed(hdir):
    h = handoff.encode("job-1", "e", "IMAGE", torch.rand(1, 4, 4, 3))
    bad = bytearray(h.data)
    bad[-1] ^= 1
    handoff.Store(hdir / "in").put("job-1", "e", bytes(bad))
    with pytest.raises(handoff.HandoffRejected):
        N.DapsRecv().recv("job-1", "e", "IMAGE", timeout_s=0)
    handoff.Store(hdir / "in").put("job-2", "e", h.data)       # job-1's hand-off offered to job-2
    with pytest.raises(handoff.HandoffRejected, match="replay"):
        N.DapsRecv().recv("job-2", "e", "IMAGE", timeout_s=0)


def test_recv_is_never_cached():
    assert N.DapsRecv.IS_CHANGED() != N.DapsRecv.IS_CHANGED()   # NaN: ComfyUI re-runs it every time


class FakeCuda:
    def __init__(self, total_gb):
        self.total, self.frac = total_gb * memcap.GIB, None

    def is_available(self):
        return True

    def get_device_properties(self, d):
        return types.SimpleNamespace(total_memory=self.total)

    def set_per_process_memory_fraction(self, f, d):
        self.frac = f


def test_memcap_node_and_flags():
    memcap.reset()
    with pytest.raises(memcap.MemCapMissing):
        N.DapsMemCap().check(24.0)                  # a worker without a cap fails every sub-job
    fake = types.SimpleNamespace(cuda=FakeCuda(120))
    assert memcap.apply(24, fake) == pytest.approx(0.2)
    assert fake.cuda.frac == pytest.approx(0.2)
    assert "cap 24 GB" in N.DapsMemCap().check(24.0)["result"][0]
    with pytest.raises(memcap.MemCapMissing):
        N.DapsMemCap().check(12.0)                  # placed as a 12 GB card, worker allows 24
    assert memcap.worker_flags(24, 120) == ["--reserve-vram", "96.000"]
    with pytest.raises(ValueError):
        memcap.worker_flags(130, 120)
    memcap.reset()


def test_memcap_refuses_without_cuda():
    nocuda = types.SimpleNamespace(cuda=types.SimpleNamespace(is_available=lambda: False))
    with pytest.raises(memcap.MemCapMissing):
        memcap.apply(12, nocuda)
