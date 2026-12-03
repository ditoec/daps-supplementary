"""checks/ with synthetic tensors and a synthetic frozen file (threshold values are test inputs)."""
import hashlib
import json

import pytest
import torch

from daps import checks
from daps.checks import metrics


def frozen_file(tmp_path, body=None, frozen=True):
    body = body or {"schema": "daps.freeze/v1", "frozen": frozen, "checks": {
        "VAEDecode": {"mode": "tolerance", "metric": "psnr", "threshold": 40.0},
        "CLIPTextEncode": {"mode": "exact"},
        "LatentUpscaleBy": {"mode": "tolerance", "metric": "max_abs", "threshold": 1e-3},
        "Canny": {"mode": "inherit"}}}
    p = tmp_path / "freeze_test.json"
    p.write_text(json.dumps(body))
    return p, hashlib.sha256(p.read_bytes()).hexdigest()


def test_thresholds_only_from_frozen_hashed_file(tmp_path):
    p, h = frozen_file(tmp_path)
    d = checks.load(p, h)
    assert set(checks.checks_from_freeze(d)) == {"VAEDecode", "CLIPTextEncode", "LatentUpscaleBy", "Canny"}
    with pytest.raises(checks.FreezeError, match="does not match"):
        checks.load(p, "0" * 64)
    with pytest.raises(checks.FreezeError):
        checks.load(p, "")
    p2, h2 = frozen_file(tmp_path, frozen=False)
    with pytest.raises(checks.FreezeError, match="not marked frozen"):
        checks.load(p2, h2)
    p3, h3 = frozen_file(tmp_path, {"frozen": True, "checks": {"VAEDecode": {"mode": "tolerance", "metric": "psnr"}}})
    with pytest.raises(checks.FreezeError, match="numeric threshold"):
        checks.load(p3, h3)
    with pytest.raises(ValueError):
        checks.Check("tolerance", "psnr", None)        # no threshold without the frozen file


def test_exact_and_tolerance_agree_on_identical_inputs(tmp_path):
    p, h = frozen_file(tmp_path)
    cs = checks.checks_from_freeze(checks.load(p, h))
    img = torch.rand(1, 32, 32, 3)
    cond = [[torch.randn(1, 77, 16), {"pooled_output": torch.randn(1, 8)}]]
    lat = {"samples": torch.randn(1, 4, 8, 8)}
    assert checks.check_node("VAEDecode", cs, img, img.clone()).passed is True
    assert checks.check_node("CLIPTextEncode", cs, cond, [[cond[0][0].clone(), dict(cond[0][1])]]).passed is True
    assert checks.check_node("LatentUpscaleBy", cs, lat, {"samples": lat["samples"].clone()}).passed is True
    # same identical inputs through both modes of the same metric family
    exact = checks.Check("exact").run([img], [img.clone()])
    for m, thr in (("psnr", 1.0), ("ssim", 0.5), ("cosine", 0.5), ("max_abs", 0.0), ("rel_l2", 0.0)):
        tol = checks.Check("tolerance", m, thr).run([img], [img.clone()])
        assert exact.passed is tol.passed is True, m


def test_tolerance_and_exact_reject_changes(tmp_path):
    p, h = frozen_file(tmp_path)
    cs = checks.checks_from_freeze(checks.load(p, h))
    img = torch.rand(1, 32, 32, 3)
    noisy = (img + 0.2 * torch.randn_like(img)).clamp(0, 1)
    r = checks.check_node("VAEDecode", cs, img, noisy)
    assert r.passed is False and r.score < 40.0
    tiny = img.clone()
    tiny[0, 0, 0, 0] = torch.nextafter(tiny[0, 0, 0, 0], torch.tensor(2.0))
    assert checks.Check("exact").run([img], [tiny]).passed is False      # one ulp
    assert checks.Check("tolerance", "max_abs", 1e-6).run([img], [tiny]).passed is True
    assert checks.Check("exact").run([img], [img.to(torch.float16)]).passed is False   # dtype


def test_inherit_and_samplers(tmp_path):
    p, h = frozen_file(tmp_path)
    cs = checks.checks_from_freeze(checks.load(p, h))
    r = checks.check_node("Canny", cs, torch.rand(1, 8, 8, 3), torch.rand(1, 8, 8, 3))
    assert r.mode == "inherit" and r.passed is None
    with pytest.raises(checks.NoCheck, match="ESJ"):
        checks.check_node("KSamplerTrajectory", cs, None, None)
    with pytest.raises(checks.NoCheck, match="frozen"):
        checks.check_node("ImageCompositeMasked", cs, None, None)


def test_metric_values():
    a = torch.zeros(1, 8, 8, 3)
    b = torch.full((1, 8, 8, 3), 0.1)
    assert metrics.max_abs(a, b) == pytest.approx(0.1)
    assert metrics.psnr(a, b) == pytest.approx(20.0)
    assert metrics.psnr(a, a) == float("inf")
    assert metrics.cosine(torch.tensor([1.0, 0.0]), torch.tensor([0.0, 1.0])) == pytest.approx(0.0)
    assert metrics.ssim(b, b) == pytest.approx(1.0)
    assert metrics.rel_l2(b, b) == 0.0
