"""Comparison metrics for per-node checks (research plan §6, honest variation): bitwise equality,
max-abs and relative L2 error, PSNR and SSIM for images, cosine similarity for embeddings.
LPIPS needs a network and its weights (not downloaded here); it is available when the ``lpips``
package and weights are installed on the verifier, and raises otherwise.

Each metric has a direction: ``higher`` (similarity: pass when score ≥ threshold) or ``lower``
(error: pass when score ≤ threshold).
"""
from __future__ import annotations

import math

import torch
import torch.nn.functional as F

DIRECTION = {"max_abs": "lower", "rel_l2": "lower", "lpips": "lower",
             "psnr": "higher", "ssim": "higher", "cosine": "higher"}


def bitwise_equal(a: torch.Tensor, b: torch.Tensor) -> bool:
    if a.dtype != b.dtype or a.shape != b.shape:
        return False
    a, b = a.detach().cpu().contiguous(), b.detach().cpu().contiguous()
    return torch.equal(a.reshape(-1).view(torch.uint8), b.reshape(-1).view(torch.uint8))


def _f(t: torch.Tensor) -> torch.Tensor:
    return t.detach().to("cpu", torch.float64)


def max_abs(a, b) -> float:
    return float((_f(a) - _f(b)).abs().max())


def rel_l2(a, b) -> float:
    ref = float(torch.linalg.vector_norm(_f(b)))
    return float(torch.linalg.vector_norm(_f(a) - _f(b))) / ref if ref > 0 else float(torch.linalg.vector_norm(_f(a)))


def psnr(a, b, data_range: float = 1.0) -> float:
    """Images in ComfyUI layout [B, H, W, C], values in [0, 1]."""
    mse = float(((_f(a) - _f(b)) ** 2).mean())
    return math.inf if mse == 0 else 10 * math.log10(data_range ** 2 / mse)


def ssim(a, b, data_range: float = 1.0, win: int = 7) -> float:
    """Mean SSIM (Wang et al. 2004) with a uniform win×win window, per channel, on [B, H, W, C] images."""
    x, y = _f(a).permute(0, 3, 1, 2), _f(b).permute(0, 3, 1, 2)
    c1, c2 = (0.01 * data_range) ** 2, (0.03 * data_range) ** 2
    pool = lambda t: F.avg_pool2d(t, win, 1)  # noqa: E731
    mx, my = pool(x), pool(y)
    sxx, syy, sxy = pool(x * x) - mx * mx, pool(y * y) - my * my, pool(x * y) - mx * my
    s = ((2 * mx * my + c1) * (2 * sxy + c2)) / ((mx * mx + my * my + c1) * (sxx + syy + c2))
    return float(s.mean())


def cosine(a, b) -> float:
    x, y = _f(a).reshape(-1), _f(b).reshape(-1)
    den = float(torch.linalg.vector_norm(x) * torch.linalg.vector_norm(y))
    return float(x @ y) / den if den > 0 else (1.0 if torch.equal(x, y) else 0.0)


def lpips(a, b) -> float:  # pragma: no cover - needs weights
    try:
        import lpips as _lp
    except ImportError as e:
        raise RuntimeError("LPIPS needs the lpips package and its weights on the verifier") from e
    net = _lp.LPIPS(net="alex", verbose=False)
    x, y = _f(a).float().permute(0, 3, 1, 2) * 2 - 1, _f(b).float().permute(0, 3, 1, 2) * 2 - 1
    return float(net(x, y).mean())


METRICS = {"max_abs": max_abs, "rel_l2": rel_l2, "psnr": psnr, "ssim": ssim, "cosine": cosine, "lpips": lpips}
