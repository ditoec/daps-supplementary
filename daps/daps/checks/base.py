"""Check modes (runbook 3.7): ``exact``, ``tolerance(metric, threshold)``, ``inherit``.

* exact: the verifier's re-execution is bitwise equal to the provider's output (dtype, shape, bytes).
* tolerance: a metric between the two is within the frozen threshold (direction per metric).
* inherit: the node is not checked on its own; it is cheap, and its output is recomputed by the
  downstream sub-job's provider or by the verifier as part of the downstream check. The verdict
  is ``None`` with the reason, and the downstream check covers it.

A check compares tensors already extracted from the node's output by the node-type module
(``checks.nodes``); it never sees attack labels (see ``attacks.strip_labels``).
"""
from __future__ import annotations

from dataclasses import dataclass

import torch

from . import metrics


@dataclass(frozen=True)
class CheckResult:
    mode: str
    passed: bool | None
    score: float | None = None
    metric: str | None = None
    threshold: float | None = None
    reason: str = ""


@dataclass(frozen=True)
class Check:
    mode: str
    metric: str | None = None
    threshold: float | None = None

    def __post_init__(self):
        if self.mode not in ("exact", "tolerance", "inherit"):
            raise ValueError(self.mode)
        if self.mode == "tolerance" and (self.metric not in metrics.METRICS or self.threshold is None):
            raise ValueError("tolerance needs a known metric and a threshold (from the frozen file)")

    def run(self, provider: list[torch.Tensor], verifier: list[torch.Tensor]) -> CheckResult:
        if self.mode == "inherit":
            return CheckResult("inherit", None, reason="covered by the downstream check")
        if len(provider) != len(verifier):
            return CheckResult(self.mode, False, reason="different number of output tensors")
        if self.mode == "exact":
            ok = all(metrics.bitwise_equal(a, b) for a, b in zip(provider, verifier))
            return CheckResult("exact", ok, 1.0 if ok else 0.0)
        for a, b in zip(provider, verifier):
            if a.shape != b.shape:
                return CheckResult("tolerance", False, metric=self.metric, threshold=self.threshold,
                                   reason=f"shape {tuple(a.shape)} != {tuple(b.shape)}")
        fn = metrics.METRICS[self.metric]
        scores = [fn(a, b) for a, b in zip(provider, verifier)]
        if metrics.DIRECTION[self.metric] == "higher":
            score = min(scores)
            ok = score >= self.threshold
        else:
            score = max(scores)
            ok = score <= self.threshold
        return CheckResult("tolerance", ok, score, self.metric, self.threshold)
