"""Attack switches AD1-AD9 (runbook 3.9) and the label firewall (as in the ESJ orchestrator/verifier.py)."""
import json

import pytest
import torch

from daps import attacks as A
from daps import checks, handoff, workloads
from daps.dag import DAG
from tests.unit.fakecomfy import FakeComfy


def w(wid):
    return workloads.instantiate(wid, ["p"] * 4, 1, f"job-{wid}")


@pytest.mark.parametrize("fn,wid,removed_model", [
    (A.ad1_tiny_vae, "W2", "sdxl_vae.safetensors"),
    (A.ad1_tiny_vae, "W4", "sdxl_vae.safetensors"),
    (A.ad2_lanczos, "W4", "RealESRGAN_x4plus.pth"),
    (lambda wf: A.ad3_hires(wf, None), "W4", None),
    (lambda wf: A.ad4_controlnet(wf, None), "W4", "controlnet-canny-sdxl-1.0.fp16.safetensors"),
    (A.ad5_skip_refiner, "W2", "sd_xl_refiner_1.0.safetensors"),
])
def test_workflow_switches_apply_and_record_saving(fn, wid, removed_model):
    wf = w(wid)
    out, rec = fn(wf)
    DAG.from_api(out)                                   # still a valid workflow at the pinned commit
    assert out != wf and rec.attack in A.ATTACKS
    if removed_model:
        assert removed_model in rec.saving["models_not_loaded"]
    else:
        assert rec.saving["nodes_not_run"]


def test_reduced_steps_and_strength_variants():
    out, rec = A.ad3_hires(w("W4"), 0.5)
    assert out["23"]["inputs"]["steps"] == 10 and rec.saving["steps_saved"] == 10
    out, rec = A.ad4_controlnet(w("W4"), 0.5)
    assert out["21"]["inputs"]["strength"] == 0.5 and rec.variant == "strength_cut"


@pytest.mark.parametrize("fn", [A.ad2_lanczos, A.ad5_skip_refiner, lambda wf: A.ad4_controlnet(wf, None)])
def test_not_applicable_on_w1(fn):
    with pytest.raises(A.NotApplicable):
        fn(w("W1"))


def test_ad9_flags_exist_at_pinned_commit():
    flags, rec = A.ad9_low_precision("text_encoder_fp8")
    assert flags == ["--fp8_e4m3fn-text-enc"] and rec.attack == "AD9"
    with pytest.raises(ValueError):
        A.ad9_low_precision("int4")


def test_ad6_replay_verbatim_rejected_rebound_accepted_by_receiver():
    old = handoff.encode("job-OLD", "3.0=>s1", "LATENT", {"samples": torch.randn(1, 4, 8, 8)})
    data, rec = A.ad6_replay(old, "job-NEW", rebind=False)
    with pytest.raises(handoff.HandoffRejected):
        handoff.decode(data, "job-NEW", "3.0=>s1")
    data, rec = A.ad6_replay(old, "job-NEW", rebind=True)
    value, _ = handoff.decode(data, "job-NEW", "3.0=>s1")     # receiver cannot tell: caught by verification
    assert rec.variant == "rebound" and torch.equal(value["samples"], handoff.decode(old.data, "job-OLD", "3.0=>s1")[0]["samples"])


def test_ad7_and_ad8():
    lat = {"samples": torch.rand(1, 4, 8, 8)}
    fab, rec = A.ad7_fabricate("LATENT", lat)
    assert fab["samples"].shape == lat["samples"].shape and not torch.equal(fab["samples"], lat["samples"])
    tol = checks.Check("tolerance", "max_abs", 1e-3)          # stands in for a frozen check (test value)
    pert, rec = A.ad8_perturb("LATENT", lat, tol)
    assert tol.run([pert["samples"]], [lat["samples"]]).passed is True        # inside the tolerance
    assert checks.Check("exact").run([pert["samples"]], [lat["samples"]]).passed is False
    img = torch.rand(1, 16, 16, 3)
    tol2 = checks.Check("tolerance", "psnr", 30.0)
    p2, _ = A.ad8_perturb("IMAGE", img, tol2)
    assert tol2.run([p2], [img]).passed is True
    with pytest.raises(A.NotApplicable):
        A.ad8_perturb("LATENT", lat, checks.Check("exact"))


def test_attacked_run_differs_from_honest_reexecution(tmp_path):
    """The provider runs the attacked sub-workflow; the verifier re-executes the honest one from the
    same inputs; the outputs differ (fake executor)."""
    f = FakeComfy(tmp_path / "w")
    from daps.comfyclient import ComfyClient
    c = ComfyClient(f.url)
    try:
        honest = w("W4")
        attacked, _ = A.ad2_lanczos(honest)
        out = []
        for wf in (honest, attacked):
            h = c.wait(c.submit(wf), timeout_s=30, poll_s=0.005)
            (img,) = ComfyClient.output_images(h)
            out.append(c.view(img["filename"]))
        assert out[0] != out[1]
    finally:
        f.stop()


def test_labels_never_reach_verifier_inputs(tmp_path):
    honest = w("W4")
    attacked, rec = A.ad1_tiny_vae(honest)
    A.write_label(tmp_path, "job-W4", "s1", rec)
    row = json.loads((tmp_path / "labels.jsonl").read_text())
    assert row["attack"] == "AD1"
    vin = A.verifier_inputs("job-W4", "s1", honest, {"3.0=>s1": b"\x00"}, {"8.0=>s2": "ab" * 32}, "cd" * 32)
    blob = json.dumps({k: (v if k != "inputs" else list(v)) for k, v in vin.items()})
    for leak in ("AD1", "attack", "tiny_decoder", "taesdxl", "saving"):
        assert leak not in blob
    # as in the ESJ verifier: a row carrying the label loses it before anything reads it
    assert A.strip_labels({**vin, "attack": "AD1", "variant": "x", "saving": {}}) == vin
