"""Score detected events against corpus labels.

A label is matched by a detected event of the same type and reference (for suggestions:
an overlapping passage, e.g. LUK.15.18 for LUK.15.17-20) emitted
between ``early_s`` before and ``window_s`` after the labeled time. Each
detection can match one label only (earliest first).

Besides precision/recall/latency we count the mistakes that matter on a Sunday:

* ``wrong_auto``  - something went on screen by itself that should not have (the worst error)
* ``unsafe_auto`` - a suggestion-only label was auto-projected (breaks the "never auto-project" rule)
* ``missed_auto`` - right answer, but it waited for a click when the label said auto was fine
* ``wrong_translation`` - right verse, but not the translation the preacher asked for
* ``revisions`` - a pick was later corrected on screen ("John 3:16" -> "John 3:16-18")

An event with ``meta["replaces"]`` revises the latest earlier event with that reference: the
pair counts once, with the revised reference / translation and the time of the first showing.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from projector.bench.corpus import Label
from projector.bible.refs import overlaps
from projector.events import DetectedEvent, normalize_ref
from projector.latency import describe


@dataclass
class ItemScore:
    item_id: str
    tp: list[tuple[Label, DetectedEvent]] = field(default_factory=list)
    fn: list[Label] = field(default_factory=list)
    fp: list[DetectedEvent] = field(default_factory=list)


def match_item(
    item_id: str,
    labels: list[Label],
    detected: list[DetectedEvent],
    window_s: float = 5.0,
    early_s: float = 2.5,
) -> ItemScore:
    score = ItemScore(item_id)
    pool = collapse_revisions(detected)
    used = [False] * len(pool)
    for lb in sorted(labels, key=lambda x: x.t):
        hit = None
        for i, ev in enumerate(pool):
            if used[i] or ev.type != lb.type:
                continue
            same = overlaps(ev.ref, lb.ref) if lb.type == "suggestion" else normalize_ref(ev.ref) == lb.ref
            if not same:
                continue
            # An allusion is often clear before its sentence ends (the label's time): allow more earliness.
            early = max(early_s, 8.0) if lb.type == "suggestion" else early_s
            if lb.t - early <= ev.t <= lb.t + window_s:
                hit = i
                break
        if hit is None:
            score.fn.append(lb)
        else:
            used[hit] = True
            score.tp.append((lb, pool[hit]))
    score.fp = [ev for i, ev in enumerate(pool) if not used[i]]
    return score


def collapse_revisions(detected: list[DetectedEvent]) -> list[DetectedEvent]:
    out: list[DetectedEvent] = []
    for ev in sorted(detected, key=lambda e: e.t):
        old = ev.meta.get("replaces") if ev.meta else None
        target = next((o for o in reversed(out) if o.ref == old), None) if old else None
        if target is None:
            out.append(ev)
            continue
        revised = DetectedEvent(target.t, ev.type, ev.ref, ev.mode, ev.confidence, ev.translation, dict(ev.meta))
        revised.meta["revisions"] = int(target.meta.get("revisions", 0)) + (1 if ev.ref != target.ref else 0)
        out[out.index(target)] = revised
    return out


def _ratio(a: int, b: int) -> float | None:
    return round(a / b, 4) if b else None


def aggregate(scores: list[ItemScore]) -> dict[str, object]:
    types = sorted(
        {lb.type for s in scores for lb in s.fn}
        | {lb.type for s in scores for lb, _ in s.tp}
        | {ev.type for s in scores for ev in s.fp}
    )
    per_type: dict[str, object] = {}
    for ty in types:
        tp = [(lb, ev) for s in scores for lb, ev in s.tp if lb.type == ty]
        fn = [lb for s in scores for lb in s.fn if lb.type == ty]
        fp = [ev for s in scores for ev in s.fp if ev.type == ty]
        precision = _ratio(len(tp), len(tp) + len(fp))
        recall = _ratio(len(tp), len(tp) + len(fn))
        f1 = (
            round(2 * precision * recall / (precision + recall), 4)
            if precision and recall
            else (0.0 if precision is not None and recall is not None else None)
        )
        per_type[ty] = {
            "labels": len(tp) + len(fn),
            "detected": len(tp) + len(fp),
            "tp": len(tp),
            "fn": len(fn),
            "fp": len(fp),
            "precision": precision,
            "recall": recall,
            "f1": f1,
            "latency_ms": describe([(ev.t - lb.t) * 1000 for lb, ev in tp]),
            "wrong_auto": sum(1 for ev in fp if ev.mode == "auto"),
            "unsafe_auto": sum(1 for lb, ev in tp if lb.expect == "suggest" and ev.mode == "auto"),
            "missed_auto": sum(1 for lb, ev in tp if lb.expect == "auto" and ev.mode != "auto"),
            "revisions": sum(int(ev.meta.get("revisions", 0)) for _, ev in tp) + sum(int(ev.meta.get("revisions", 0)) for ev in fp),
            "wrong_translation": sum(
                1 for lb, ev in tp if lb.translation and ev.translation and lb.translation != ev.translation
            ),
        }
    return {
        "items": len(scores),
        "by_type": per_type,
        "misses": [
            {"item": s.item_id, "t": lb.t, "type": lb.type, "ref": lb.ref, "note": lb.note} for s in scores for lb in s.fn
        ],
        "false_alarms": [
            {"item": s.item_id, "t": round(ev.t, 3), "type": ev.type, "ref": ev.ref, "mode": ev.mode}
            for s in scores
            for ev in s.fp
        ],
    }
