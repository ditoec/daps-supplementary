"""Provider availability from traces (runbook 3.6b, trace-driven part).

A trace gives, per provider, the intervals in which its owner has taken the card back
(``unavailable``), over an observation window. From it this module derives

* reclaim and return events for the simulator and the testbed's trace-driven reclaims;
* each provider's availability history: available-interval lengths, the exponential departure rate
  λ (maximum likelihood: departures / available time), and the empirical survival function;
* a fit check of the exponential model (Kolmogorov–Smirnov statistic and, if scipy is present,
  its p-value). If the fit is rejected, the policy and the C5 departure term use the empirical
  survival (spec §8, :func:`daps.theory.work_lost_empirical`).

Trace file (JSON)::

    {"schema": "daps.availability_trace/v1", "source": "<trace name and licence>",
     "window": [t0, t1],
     "providers": {"<label>": [[off_start, off_end], ...]}}

Public volunteer-computing traces (e.g. the Failure Trace Archive) are converted into this form by
a script, after the licence and fit check (gap report G6); this module only reads the result.
The real ``spark_run.py`` stop is the other reclaim source (reclaim_source = spark_run).
"""
from __future__ import annotations

import json
import math
from bisect import bisect_right
from dataclasses import dataclass
from pathlib import Path

import numpy as np


@dataclass(frozen=True)
class Event:
    t: float
    provider: str
    kind: str          # "reclaim" (owner takes the card back) or "return"


@dataclass
class Trace:
    window: tuple[float, float]
    off: dict[str, list[tuple[float, float]]]
    source: str = ""

    @classmethod
    def load(cls, path: str | Path) -> "Trace":
        d = json.loads(Path(path).read_text())
        if d.get("schema") != "daps.availability_trace/v1":
            raise ValueError(f"{path}: unknown schema {d.get('schema')!r}")
        return cls(tuple(d["window"]), {k: [tuple(x) for x in v] for k, v in d["providers"].items()}, d.get("source", ""))

    def validate(self) -> None:
        t0, t1 = self.window
        for p, iv in self.off.items():
            last = t0
            for a, b in sorted(iv):
                if not (t0 <= a < b <= t1) or a < last:
                    raise ValueError(f"{p}: bad or overlapping interval {(a, b)}")
                last = b

    def events(self) -> list[Event]:
        ev = []
        for p, iv in self.off.items():
            for a, b in iv:
                ev += [Event(a, p, "reclaim"), Event(b, p, "return")]
        return sorted(ev, key=lambda e: (e.t, e.provider, e.kind))

    def available_at(self, p: str, t: float) -> bool:
        return not any(a <= t < b for a, b in self.off.get(p, []))

    def next_reclaim(self, p: str, t: float) -> float:
        """First reclaim time strictly after t (inf if none in the window)."""
        starts = sorted(a for a, _ in self.off.get(p, []))
        i = bisect_right(starts, t)
        return starts[i] if i < len(starts) else math.inf

    def available_intervals(self, p: str) -> tuple[list[float], int]:
        """Lengths of available intervals and how many of them ended in a reclaim (the last one is
        censored by the window end)."""
        t0, t1 = self.window
        out, ends = [], 0
        last = t0
        for a, b in sorted(self.off.get(p, [])):
            if a > last:
                out.append(a - last)
                ends += 1
            last = b
        if t1 > last:
            out.append(t1 - last)
        return out, ends


def rate_mle(lengths: list[float], departures: int) -> float:
    """Exponential departure rate with censoring: departures / total available time."""
    tot = sum(lengths)
    return departures / tot if tot > 0 else 0.0


def history(trace: Trace) -> dict[str, dict]:
    """Per-provider availability history for the scheduler's departure term (f)."""
    out = {}
    for p in trace.off:
        lens, dep = trace.available_intervals(p)
        out[p] = {"available_s": sum(lens), "departures": dep, "lambda": rate_mle(lens, dep),
                  "intervals": lens}
    return out


def survival(lengths: list[float]):
    """Empirical survival S(t) = P(available interval > t) (uncensored lengths)."""
    xs = np.sort(np.asarray(lengths, dtype=float))
    n = len(xs)

    def S(t: float) -> float:
        return float((n - np.searchsorted(xs, t, side="right")) / n) if n else 1.0
    return S


def ks_exponential(lengths: list[float], lam: float | None = None) -> dict:
    """Kolmogorov–Smirnov distance between the lengths and Exp(λ) (λ = 1/mean if not given)."""
    xs = np.sort(np.asarray(lengths, dtype=float))
    n = len(xs)
    if n == 0:
        return {"n": 0, "D": None, "p": None}
    lam = lam if lam is not None else 1.0 / xs.mean()
    F = 1 - np.exp(-lam * xs)
    i = np.arange(1, n + 1)
    D = float(max((i / n - F).max(), (F - (i - 1) / n).max()))
    try:
        from scipy.stats import kstwo
        p = float(kstwo.sf(D, n))
    except Exception:  # scipy absent: statistic only
        p = None
    return {"n": n, "D": D, "p": p, "lambda": lam, "note": "λ estimated from the same data: p is approximate"}


def synthetic_onoff(rng: np.random.Generator, providers: list[str], window: tuple[float, float],
                    mean_on: float, mean_off: float, shape: float = 1.0) -> Trace:
    """Synthetic on/off trace (Weibull on-times with ``shape``; shape 1 = exponential). Used for
    tests and for the 'synthetic on/off models fitted to' a real trace (plan §6)."""
    t0, t1 = window
    off = {}
    for p in providers:
        t, iv = t0, []
        while True:
            on = mean_on * rng.weibull(shape) / math.gamma(1 + 1 / shape)
            t += on
            if t >= t1:
                break
            d = rng.exponential(mean_off)
            iv.append((t, min(t + d, t1)))
            t += d
            if t >= t1:
                break
        off[p] = iv
    return Trace(window, off, source="synthetic")


def apply_history(providers, hist: dict[str, dict]) -> None:
    """Set each provider's departure rate λ (scheduler term f) from its availability history."""
    for p in providers:
        if p.id in hist:
            p.departure_rate = hist[p.id]["lambda"]


class TraceDriver:
    """Replays a trace's reclaim and return events against a live coordinator (testbed, runbook 3.6b):
    at trace time t (scaled by ``speed``, seconds of trace per second of wall time) it calls
    ``coordinator.reclaim(provider, source="trace")`` or ``coordinator.release_owner(provider)``."""

    def __init__(self, coordinator, trace: Trace, speed: float = 1.0, providers: set | None = None):
        import threading

        self.c, self.trace, self.speed = coordinator, trace, speed
        self.providers = providers
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self._run, daemon=True)
        self.fired: list[Event] = []

    def start(self):
        self._t0 = __import__("time").monotonic()
        self._thread.start()
        return self

    def _run(self):
        import time

        t_origin = self.trace.window[0]
        for e in self.trace.events():
            if self.providers is not None and e.provider not in self.providers:
                continue
            due = self._t0 + (e.t - t_origin) / self.speed
            while not self._stop.is_set() and time.monotonic() < due:
                time.sleep(min(0.01, max(0.0, due - time.monotonic())))
            if self._stop.is_set():
                return
            if e.kind == "reclaim":
                self.c.reclaim(e.provider, source="trace")
            else:
                self.c.release_owner(e.provider)
            self.fired.append(e)

    def stop(self):
        self._stop.set()
        self._thread.join(timeout=5)
