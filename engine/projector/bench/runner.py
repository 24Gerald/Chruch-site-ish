"""Replay corpus items through a detector and score the result.

Phase 0 replays the labeled transcripts (no audio yet), so a run measures the
detection logic and its processing time. ``asr_delay_ms`` adds a fixed delay
standing in for speech recognition until Phase 2 replays real audio through
real ASR; with audio, the delay is measured instead of assumed.
"""

from __future__ import annotations

import time

from projector.bench.corpus import CorpusItem
from projector.bench.score import aggregate, match_item
from projector.bench.systems import SYSTEMS, Detector
from projector.events import DetectedEvent
from projector.latency import LatencyRecorder, Stage


def run_item(
    item: CorpusItem,
    detector: Detector,
    recorder: LatencyRecorder,
    asr_delay_ms: float = 0.0,
) -> list[DetectedEvent]:
    detector.reset()
    out: list[DetectedEvent] = []
    asr_delay_ns = int(asr_delay_ms * 1e6)
    for idx, seg in enumerate(item.transcript):
        start = time.perf_counter_ns()
        # Origin = when the words ended; the simulated ASR delay happened before we got them.
        trace = recorder.start(f"{item.id}#{idx}", origin_ns=start - asr_delay_ns)
        trace.mark(Stage.ASR_FINAL, at_ns=start)
        with trace.span(Stage.DETECT):
            events = detector.feed(seg)
        proc_s = (time.perf_counter_ns() - start) / 1e9
        for ev in events:
            ev.t = seg.t1 + asr_delay_ms / 1000 + proc_s
            out.append(ev)
        if events:
            trace.kind = events[0].type
            trace.meta = {"refs": [e.ref for e in events]}
            recorder.finish(trace)
    return out


def run_benchmark(
    items: list[CorpusItem],
    system: str = "naive",
    asr_delay_ms: float = 0.0,
    window_s: float = 5.0,
) -> dict[str, object]:
    if system not in SYSTEMS:
        raise KeyError(f"unknown system {system!r}; choose from {sorted(SYSTEMS)}")
    detector = SYSTEMS[system]()
    recorder = LatencyRecorder()
    scores = []
    for item in items:
        detected = run_item(item, detector, recorder, asr_delay_ms)
        scores.append(match_item(item.id, item.labels, detected, window_s=window_s))
    report = aggregate(scores)
    report["system"] = system
    report["asr_delay_ms"] = asr_delay_ms
    report["pipeline_latency"] = recorder.summary()
    return report


def format_report(report: dict[str, object]) -> str:
    lines = [f"system={report['system']}  items={report['items']}  asr_delay_ms={report['asr_delay_ms']}", ""]
    header = f"{'type':<11}{'labels':>7}{'tp':>5}{'fp':>5}{'fn':>5}{'prec':>7}{'recall':>8}{'f1':>7}{'p50 ms':>9}{'p90 ms':>9}{'wrongAuto':>11}{'unsafeAuto':>12}"
    lines.append(header)
    lines.append("-" * len(header))

    def f(x: object) -> str:
        return "-" if x is None else (f"{x:.2f}" if isinstance(x, float) else str(x))

    for ty, m in report["by_type"].items():  # type: ignore[union-attr]
        lat = m["latency_ms"]
        lines.append(
            f"{ty:<11}{m['labels']:>7}{m['tp']:>5}{m['fp']:>5}{m['fn']:>5}{f(m['precision']):>7}{f(m['recall']):>8}"
            f"{f(m['f1']):>7}{f(lat.get('p50')):>9}{f(lat.get('p90')):>9}{m['wrong_auto']:>11}{m['unsafe_auto']:>12}"
        )
    misses = report["misses"]
    if misses:
        lines += ["", f"misses ({len(misses)}):"]  # type: ignore[arg-type]
        for x in misses:  # type: ignore[union-attr]
            lines.append(f"  {x['item']} @{x['t']:.1f}s {x['type']} {x['ref']}  {x['note']}")
    fas = report["false_alarms"]
    if fas:
        lines += ["", f"false alarms ({len(fas)}):"]  # type: ignore[arg-type]
        for x in fas:  # type: ignore[union-attr]
            lines.append(f"  {x['item']} @{x['t']:.1f}s {x['type']} {x['ref']} ({x['mode']})")
    return "\n".join(lines)
