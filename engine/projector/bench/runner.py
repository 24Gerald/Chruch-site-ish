"""Replay corpus items through a detector and score the result.

Two modes:

* transcript (default): the hand-corrected transcripts are replayed, so a run measures
  detection on its own; ``asr_delay_ms`` adds an assumed recognition delay.
  Items derived from others (synthetic speech) are skipped, as their text is a copy.
* audio (``make_recognizer``): each item's audio goes through VAD and real ASR, the
  detector sees what was actually heard, and latency is measured, not assumed.
"""

from __future__ import annotations

import time
from dataclasses import replace
from typing import Callable

from projector.bench.corpus import CorpusItem
from projector.bench.score import aggregate, match_item
from projector.bench.systems import SYSTEMS, Detector
from projector.events import DetectedEvent, TranscriptSegment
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
        base = seg.available_at if seg.available_at is not None else seg.t1 + asr_delay_ms / 1000
        for ev in events:
            ev.t = base + proc_s
            out.append(ev)
        if events:
            trace.kind = events[0].type
            trace.meta = {"refs": [e.ref for e in events]}
            recorder.finish(trace)
    return out


def transcribe_item(item: CorpusItem, make_recognizer: Callable[[], object], fixed_decode_s: float | None = None) -> tuple[CorpusItem, dict[str, object]]:
    """Run the item's audio through VAD + ASR; return a copy whose transcript is what ASR heard."""
    from projector.asr.biasing import BookNameCorrector
    from projector.asr.wer import wer
    from projector.audio import FileSource
    from projector.pipeline import Pipeline

    rec = make_recognizer()
    if fixed_decode_s is not None and hasattr(rec, "fixed_step_s"):
        rec.fixed_step_s = max(rec.step_s, 1.2 * fixed_decode_s)  # type: ignore[attr-defined]
    pipe = Pipeline(rec, corrector=BookNameCorrector(), simulate=True, fixed_decode_s=fixed_decode_s)  # type: ignore[arg-type]
    segs = []
    for u in pipe.run(FileSource(item.audio).frames()):  # type: ignore[arg-type]
        if u.kind == "final" and not u.words:
            continue
        text = str(u.meta.get("corrected_text") or u.text)
        segs.append(TranscriptSegment(u.t0, u.t1, text, u.kind == "final", u.emitted_at, bool(u.meta.get("end_of_speech"))))
    reference = " ".join(s.text for s in item.transcript)
    heard = " ".join(s.text for s in segs if s.final)
    w, errs, n = wer(reference, heard)
    lat = pipe.recorder.summary(kind="asr")["stages_ms"]
    info = {
        "item": item.id,
        "accent": item.tags.get("accent", "unknown"),
        "wer": round(w, 4),
        "errors": errs,
        "words": n,
        "rtf": round(pipe.stats.realtime_factor, 3),
        "final_latency_ms": lat.get("asr_final", {}),
        "heard": heard,
    }
    return replace(item, transcript=segs), info


def run_benchmark(
    items: list[CorpusItem],
    system: str = "naive",
    asr_delay_ms: float = 0.0,
    window_s: float = 5.0,
    make_recognizer: Callable[[], object] | None = None,
    fixed_decode_s: float | None = None,
) -> dict[str, object]:
    """Score ``system`` on the corpus.

    With ``make_recognizer`` only items that have audio are used, and the detector sees
    what the recogniser heard (and when), instead of the hand-corrected transcript.
    """
    if system not in SYSTEMS:
        raise KeyError(f"unknown system {system!r}; choose from {sorted(SYSTEMS)}")
    detector = SYSTEMS[system]()
    recorder = LatencyRecorder()
    scores, asr_rows, skipped = [], [], []
    for item in items:
        if make_recognizer is not None:
            if not item.audio or not item.audio.exists():
                skipped.append(item.id)
                continue
            item, info = transcribe_item(item, make_recognizer, fixed_decode_s)
            asr_rows.append(info)
        elif item.derived_from:
            continue
        detected = run_item(item, detector, recorder, 0.0 if make_recognizer else asr_delay_ms)
        scores.append(match_item(item.id, item.labels, detected, window_s=window_s))
    report = aggregate(scores)
    report["system"] = system
    report["asr_delay_ms"] = "measured" if make_recognizer else asr_delay_ms
    report["pipeline_latency"] = recorder.summary()
    if make_recognizer is not None:
        by_accent: dict[str, list[int]] = {}
        for r in asr_rows:
            e = by_accent.setdefault(str(r["accent"]), [0, 0])
            e[0] += int(r["errors"])  # type: ignore[arg-type]
            e[1] += int(r["words"])  # type: ignore[arg-type]
        report["asr"] = {
            "items": asr_rows,
            "wer_by_accent": {k: round(e / n, 4) if n else None for k, (e, n) in by_accent.items()},
            "skipped_without_audio": skipped,
        }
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
    asr = report.get("asr")
    if asr:
        lines += ["", "speech recognition:"]
        for r in asr["items"]:  # type: ignore[index]
            lat = r["final_latency_ms"]
            lines.append(f"  {r['item']:<40} accent={r['accent']:<14} WER {r['wer']:.1%}  RTF {r['rtf']:.2f}  final p50 {lat.get('p50', '-')} ms")
        lines.append(f"  WER by accent: {asr['wer_by_accent']}")  # type: ignore[index]
        if asr["skipped_without_audio"]:  # type: ignore[index]
            lines.append(f"  skipped (no audio): {', '.join(asr['skipped_without_audio'])}")  # type: ignore[index]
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
