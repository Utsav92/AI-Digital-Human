"""Latency metrics with median / p95 / p99. Values are only what was measured at runtime."""
from __future__ import annotations

import threading
import time
from collections import defaultdict, deque

import numpy as np


class Metrics:
    def __init__(self, maxlen: int = 2000):
        self._lock = threading.Lock()
        self._samples: dict[str, deque[float]] = defaultdict(lambda: deque(maxlen=maxlen))
        self._counters: dict[str, int] = defaultdict(int)

    def observe(self, name: str, value_ms: float) -> None:
        with self._lock:
            self._samples[name].append(float(value_ms))

    def incr(self, name: str, n: int = 1) -> None:
        with self._lock:
            self._counters[name] += n

    def summary(self) -> dict:
        with self._lock:
            out: dict = {"latency_ms": {}, "counters": dict(self._counters)}
            for k, v in self._samples.items():
                if not v:
                    continue
                a = np.asarray(v)
                out["latency_ms"][k] = {
                    "n": int(a.size),
                    "p50": round(float(np.percentile(a, 50)), 1),
                    "p95": round(float(np.percentile(a, 95)), 1),
                    "p99": round(float(np.percentile(a, 99)), 1),
                    "last": round(float(a[-1]), 1),
                }
            return out


METRICS = Metrics()


class Stopwatch:
    """Marks named points of one conversational turn, relative to a t0."""

    def __init__(self) -> None:
        self.t0 = time.perf_counter()
        self.marks: dict[str, float] = {}

    def mark(self, name: str) -> float:
        ms = (time.perf_counter() - self.t0) * 1000
        self.marks.setdefault(name, ms)
        return ms

    def since(self, name: str) -> float | None:
        if name not in self.marks:
            return None
        return (time.perf_counter() - self.t0) * 1000 - self.marks[name]
