"""Per-stage latency instrumentation.

Every piece of speech that may end up on screen gets a ``Trace``. Each pipeline
stage marks the trace when it finishes, so we can see where the time goes
(ASR vs. parsing vs. pushing to the display) and hold each stage to a budget.

Times are monotonic nanoseconds (``time.perf_counter_ns``). The trace origin is
the moment the relevant words *ended* in the audio, which is what the
congregation experiences: "how long after the pastor said it did it appear?".

Usage::

    rec = LatencyRecorder()
    tr = rec.start("utt-42")            # origin = now (or pass origin_ns=...)
    with tr.span(Stage.PARSE):
        ...
    tr.mark(Stage.DISPLAY_PUSH)
    rec.finish(tr)
    print(rec.summary())
"""

from __future__ import annotations

import json
import threading
import time
from contextlib import contextmanager
from dataclasses import dataclass, field
from enum import Enum
from pathlib import Path
from typing import Iterator


class Stage(str, Enum):
    """Pipeline stages, in the order they normally happen."""

    AUDIO_CAPTURE = "audio_capture"  # samples available to the engine
    VAD = "vad"  # speech segment detected
    ASR_PARTIAL = "asr_partial"  # first partial transcript containing the words
    ASR_FINAL = "asr_final"  # final transcript for the segment
    DETECT = "detect"  # reference parser / song matcher / suggester
    LOOKUP = "lookup"  # Bible / song text fetched
    DECIDE = "decide"  # auto-project vs. queue vs. suggest
    DISPLAY_PUSH = "display_push"  # message written to display WebSocket
    DISPLAY_ACK = "display_ack"  # display page confirms it rendered


# Budget in milliseconds for each stage, measured from the previous mark (or
# from the origin for the first mark). End-to-end target for an explicit verse
# call is ~400-800 ms. These are starting points; tighten them once Phase 2-4
# give real numbers.
DEFAULT_BUDGET_MS: dict[Stage, float] = {
    Stage.AUDIO_CAPTURE: 30,
    Stage.VAD: 50,
    Stage.ASR_PARTIAL: 350,
    Stage.ASR_FINAL: 600,
    Stage.DETECT: 5,
    Stage.LOOKUP: 1,
    Stage.DECIDE: 2,
    Stage.DISPLAY_PUSH: 5,
    Stage.DISPLAY_ACK: 50,
}
END_TO_END_TARGET_MS = 800.0


def now_ns() -> int:
    return time.perf_counter_ns()


@dataclass
class Trace:
    trace_id: str
    origin_ns: int
    kind: str = "verse"  # verse | song | suggestion
    marks: dict[Stage, int] = field(default_factory=dict)
    meta: dict[str, object] = field(default_factory=dict)

    def mark(self, stage: Stage, at_ns: int | None = None) -> None:
        """Record that ``stage`` finished. The first mark of a stage wins."""
        self.marks.setdefault(stage, now_ns() if at_ns is None else at_ns)

    @contextmanager
    def span(self, stage: Stage) -> Iterator[None]:
        """Mark ``stage`` when the block exits (even on error)."""
        try:
            yield
        finally:
            self.mark(stage)

    def ordered(self) -> list[tuple[Stage, int]]:
        return sorted(self.marks.items(), key=lambda kv: kv[1])

    def stage_ms(self) -> dict[Stage, float]:
        """Duration of each stage: from the previous mark (or origin) to this one."""
        out: dict[Stage, float] = {}
        prev = self.origin_ns
        for stage, t in self.ordered():
            out[stage] = (t - prev) / 1e6
            prev = t
        return out

    def since_origin_ms(self) -> dict[Stage, float]:
        return {s: (t - self.origin_ns) / 1e6 for s, t in self.marks.items()}

    def total_ms(self) -> float | None:
        if not self.marks:
            return None
        return (max(self.marks.values()) - self.origin_ns) / 1e6

    def over_budget(self, budget: dict[Stage, float] = DEFAULT_BUDGET_MS) -> list[Stage]:
        return [s for s, ms in self.stage_ms().items() if ms > budget.get(s, float("inf"))]

    def to_dict(self) -> dict[str, object]:
        return {
            "trace_id": self.trace_id,
            "kind": self.kind,
            "total_ms": self.total_ms(),
            "stage_ms": {s.value: round(v, 3) for s, v in self.stage_ms().items()},
            "meta": self.meta,
        }


def percentile(values: list[float], p: float) -> float:
    """Nearest-rank-with-interpolation percentile, p in [0, 100]."""
    if not values:
        raise ValueError("no values")
    xs = sorted(values)
    if len(xs) == 1:
        return xs[0]
    k = (len(xs) - 1) * p / 100.0
    lo = int(k)
    hi = min(lo + 1, len(xs) - 1)
    return xs[lo] + (xs[hi] - xs[lo]) * (k - lo)


def describe(values: list[float]) -> dict[str, float]:
    if not values:
        return {"n": 0}
    return {
        "n": len(values),
        "p50": round(percentile(values, 50), 3),
        "p90": round(percentile(values, 90), 3),
        "p99": round(percentile(values, 99), 3),
        "max": round(max(values), 3),
    }


class LatencyRecorder:
    """Collects finished traces; thread-safe. Optionally appends JSONL to a file."""

    def __init__(self, log_path: str | Path | None = None, keep: int = 10_000) -> None:
        self._lock = threading.Lock()
        self._traces: list[Trace] = []
        self._keep = keep
        self._log_path = Path(log_path) if log_path else None

    def start(self, trace_id: str, kind: str = "verse", origin_ns: int | None = None) -> Trace:
        return Trace(trace_id=trace_id, origin_ns=now_ns() if origin_ns is None else origin_ns, kind=kind)

    def finish(self, trace: Trace) -> None:
        with self._lock:
            self._traces.append(trace)
            if len(self._traces) > self._keep:
                del self._traces[: len(self._traces) - self._keep]
            if self._log_path:
                self._log_path.parent.mkdir(parents=True, exist_ok=True)
                with self._log_path.open("a", encoding="utf-8") as f:
                    f.write(json.dumps(trace.to_dict()) + "\n")

    @property
    def traces(self) -> list[Trace]:
        with self._lock:
            return list(self._traces)

    def summary(self, kind: str | None = None) -> dict[str, object]:
        traces = [t for t in self.traces if kind is None or t.kind == kind]
        per_stage: dict[str, list[float]] = {}
        for t in traces:
            for s, ms in t.stage_ms().items():
                per_stage.setdefault(s.value, []).append(ms)
        totals = [x for x in (t.total_ms() for t in traces) if x is not None]
        return {
            "traces": len(traces),
            "end_to_end_ms": describe(totals),
            "over_target": sum(1 for x in totals if x > END_TO_END_TARGET_MS),
            "stages_ms": {s: describe(v) for s, v in per_stage.items()},
        }
