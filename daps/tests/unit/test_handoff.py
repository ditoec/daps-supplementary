"""Hand-off digests, tamper and replay rejection, Merkle commitment, transport (CPU tensors)."""
import hashlib
import json

import pytest
import torch

from daps import handoff as H
from daps.handoff import HandoffRejected


def latent(seed=0):
    g = torch.Generator().manual_seed(seed)
    return {"samples": torch.randn(1, 4, 16, 16, generator=g), "batch_index": [0]}


def test_digest_definition_is_job_and_edge_bound():
    t = {"value": torch.arange(6, dtype=torch.float32).reshape(2, 3)}
    d = H.digest("job-1", "3.0=>b", "IMAGE", t, {})
    # recompute by hand from the documented definition
    lp = lambda b: len(b).to_bytes(8, "big") + b  # noqa: E731
    raw = t["value"].numpy().tobytes()
    manual = hashlib.sha256(lp(b"job-1") + lp(b"3.0=>b") + lp(b"IMAGE") + lp(b"{}") + lp(b"value") + lp(b"float32")
                            + lp(b"2x3") + len(raw).to_bytes(8, "big") + raw).hexdigest()
    assert d == manual
    assert d != H.digest("job-2", "3.0=>b", "IMAGE", t, {})
    assert d != H.digest("job-1", "3.0=>c", "IMAGE", t, {})
    # same bytes, other dtype/shape interpretation -> other digest
    assert d != H.digest("job-1", "3.0=>b", "IMAGE", {"value": t["value"].reshape(3, 2)}, {})
    assert d != H.digest("job-1", "3.0=>b", "IMAGE", {"value": t["value"].view(torch.int32)}, {})


@pytest.mark.parametrize("kind,value", [
    ("LATENT", latent()),
    ("IMAGE", torch.rand(1, 32, 32, 3)),
    ("MASK", torch.rand(1, 32, 32)),
    ("CONDITIONING", [[torch.randn(1, 77, 64), {"pooled_output": torch.randn(1, 32), "strength": 1.0}]]),
    ("CONDITIONING", [[torch.randn(1, 77, 64).to(torch.bfloat16), {}],
                      [torch.randn(1, 77, 64), {"pooled_output": None}]]),
    ("STRING", "abc"),
])
def test_round_trip_is_bit_exact(kind, value):
    h = H.encode("job-1", "e1", kind, value)
    out, dg = H.decode(h.data, "job-1", "e1")
    assert dg == h.digest
    if kind == "LATENT":
        assert torch.equal(out["samples"], value["samples"]) and out["batch_index"] == [0]
    elif kind in ("IMAGE", "MASK"):
        assert torch.equal(out, value) and out.dtype == value.dtype
    elif kind == "CONDITIONING":
        for (a, da), (b, db) in zip(out, value):
            assert a.dtype == b.dtype and torch.equal(a, b)
            assert set(da) == set(db)
    else:
        assert out == value


def test_tampered_tensor_is_rejected():
    h = H.encode("job-1", "e1", "LATENT", latent())
    data = bytearray(h.data)
    data[-5] ^= 0x01                                    # one bit of the tensor data
    with pytest.raises(HandoffRejected, match="digest mismatch"):
        H.decode(bytes(data), "job-1", "e1")


def test_tampered_metadata_is_rejected():
    from safetensors.torch import load, save
    h = H.encode("job-1", "e1", "LATENT", latent())
    meta = H._read_meta(h.data)
    meta["daps_extra"] = json.dumps({"batch_index": [1]})      # same tensors, other field, old digest
    data = save(load(h.data), metadata=meta)
    with pytest.raises(HandoffRejected, match="digest mismatch"):
        H.decode(data, "job-1", "e1")


def test_replay_of_earlier_job_is_rejected():
    old = H.encode("job-OLD", "e1", "LATENT", latent(1))
    with pytest.raises(HandoffRejected, match="replay"):
        H.decode(old.data, "job-NEW", "e1")
    # relabelling the job in the metadata does not help: the digest no longer matches
    forged = old.data.replace(b"job-OLD", b"job-NEW")
    with pytest.raises(HandoffRejected, match="digest mismatch"):
        H.decode(forged, "job-NEW", "e1")
    # a hand-off for another edge of the same job is refused too
    other = H.encode("job-NEW", "e2", "LATENT", latent(1))
    with pytest.raises(HandoffRejected, match="edge"):
        H.decode(other.data, "job-NEW", "e1")


def test_committed_digest_and_merkle_proof():
    a = H.encode("j", "3.0=>b", "LATENT", latent(1))
    b = H.encode("j", "8.0=>c", "IMAGE", torch.rand(1, 8, 8, 3))
    digests = {a.handoff_id: a.digest, b.handoff_id: b.digest}
    traj = {"3": hashlib.sha256(b"trajectory root").hexdigest()}
    root = H.subjob_commitment(digests, traj)
    proof = H.handoff_proof(digests, traj, a.handoff_id)
    H.decode(a.data, "j", a.handoff_id, expected_digest=a.digest, root=root, proof=proof)
    # a validly bound but uncommitted hand-off (sender swapped content after committing)
    swapped = H.encode("j", "3.0=>b", "LATENT", latent(2))
    with pytest.raises(HandoffRejected, match="committed"):
        H.decode(swapped.data, "j", "3.0=>b", expected_digest=a.digest)
    with pytest.raises(HandoffRejected, match="Merkle"):
        H.decode(swapped.data, "j", "3.0=>b", root=root, proof=proof)
    assert H.subjob_commitment(dict(reversed(list(digests.items()))), traj) == root   # order-free


def test_non_transferable_values_are_refused():
    with pytest.raises(TypeError):
        H.encode("j", "e", "CONDITIONING", [[torch.zeros(1), {"control": object()}]])
    with pytest.raises(ValueError):
        H.encode("j", "e", "MODEL", object())
    with pytest.raises(ValueError):
        H.encode("../etc", "e", "STRING", "x")


def test_store_and_http_transport_over_loopback(tmp_path):
    store = H.Store(tmp_path / "in")
    srv = H.Server(store, "127.0.0.1", 0)
    host, port = srv.start()
    try:
        h = H.encode("job-9", "3.0=>b", "LATENT", latent(3))
        H.push(f"{host}:{port}", h)
        data = store.get("job-9", "3.0=>b", timeout_s=2)
        out, _ = H.decode(data, "job-9", "3.0=>b", expected_digest=h.digest)
        assert torch.equal(out["samples"], latent(3)["samples"])
        bad = bytearray(H.encode("job-9", "3.0=>c", "LATENT", latent(3)).data)
        bad[-3] ^= 0xFF
        with pytest.raises(HandoffRejected, match="409"):
            H.push(f"{host}:{port}", H.Handoff("job-9", "3.0=>c", "LATENT", "", bytes(bad)))
        assert not store.path("job-9", "3.0=>c").exists()
        with pytest.raises(HandoffRejected, match="did not arrive"):
            store.get("job-9", "missing", timeout_s=0.1)
    finally:
        srv.stop()
