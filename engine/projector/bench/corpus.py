"""Load and validate the labeled test corpus (see docs/corpus.md)."""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path

from projector.events import TranscriptSegment, is_valid_ref, normalize_ref

ITEM_GLOB = "**/*.item.json"
KINDS = {"sermon", "worship", "mixed"}
EVENT_TYPES = {"verse", "song", "song_line", "suggestion"}
EXPECT = {"auto", "queue", "suggest"}


@dataclass
class Label:
    t: float
    type: str
    ref: str
    expect: str = "queue"
    note: str = ""
    translation: str | None = None


@dataclass
class CorpusItem:
    id: str
    kind: str
    path: Path
    transcript: list[TranscriptSegment]
    labels: list[Label]
    audio: Path | None = None
    tags: dict[str, str] = field(default_factory=dict)
    source: str = ""
    derived_from: str | None = None  # e.g. synthetic speech made from another item


class CorpusError(ValueError):
    pass


def validate_item_dict(d: dict, where: str = "") -> list[str]:
    errs: list[str] = []
    p = f"{where}: " if where else ""
    for key in ("id", "kind", "transcript", "events"):
        if key not in d:
            errs.append(f"{p}missing '{key}'")
    if errs:
        return errs
    if d["kind"] not in KINDS:
        errs.append(f"{p}kind must be one of {sorted(KINDS)}")
    if "consent" not in d:
        errs.append(f"{p}missing 'consent' (who agreed to this recording being used; 'synthetic' for made-up items)")
    last_t1 = -1.0
    for i, s in enumerate(d["transcript"]):
        try:
            t0, t1 = float(s["t0"]), float(s["t1"])
        except (KeyError, TypeError, ValueError):
            errs.append(f"{p}transcript[{i}] needs numeric t0/t1")
            continue
        if t1 < t0:
            errs.append(f"{p}transcript[{i}] t1 < t0")
        if t1 < last_t1:
            errs.append(f"{p}transcript[{i}] out of order")
        last_t1 = t1
        if not str(s.get("text", "")).strip():
            errs.append(f"{p}transcript[{i}] empty text")
    for i, e in enumerate(d["events"]):
        if e.get("type") not in EVENT_TYPES:
            errs.append(f"{p}events[{i}] type must be one of {sorted(EVENT_TYPES)}")
        if not is_valid_ref(str(e.get("ref", ""))):
            errs.append(f"{p}events[{i}] bad ref {e.get('ref')!r}")
        if e.get("expect", "queue") not in EXPECT:
            errs.append(f"{p}events[{i}] expect must be one of {sorted(EXPECT)}")
        if e.get("type") == "suggestion" and e.get("expect", "suggest") == "auto":
            errs.append(f"{p}events[{i}] suggestions must never expect auto-projection")
        if not isinstance(e.get("t"), (int, float)):
            errs.append(f"{p}events[{i}] needs numeric t")
    return errs


def load_item(path: Path, root: Path | None = None) -> CorpusItem:
    d = json.loads(path.read_text(encoding="utf-8"))
    errs = validate_item_dict(d, str(path))
    if errs:
        raise CorpusError("\n".join(errs))
    audio = None
    if d.get("audio"):
        audio = (root or path.parent) / d["audio"]
    return CorpusItem(
        id=d["id"],
        kind=d["kind"],
        path=path,
        # Hand transcripts are sentence by sentence: treat each as followed by a pause.
        transcript=[TranscriptSegment(float(s["t0"]), float(s["t1"]), s["text"], end_of_speech=True) for s in d["transcript"]],
        labels=sorted(
            (
                Label(
                    t=float(e["t"]),
                    type=e["type"],
                    ref=normalize_ref(e["ref"]),
                    expect=e.get("expect", "suggest" if e["type"] == "suggestion" else "queue"),
                    note=e.get("note", ""),
                    translation=e.get("translation"),
                )
                for e in d["events"]
            ),
            key=lambda lb: lb.t,
        ),
        audio=audio,
        tags=dict(d.get("tags", {})),
        source=d.get("source", ""),
        derived_from=d.get("derived_from"),
    )


DRAFTS: list[Path] = []  # items skipped because a person hasn't checked them yet


def load_corpus(root: str | Path, kind: str | None = None) -> list[CorpusItem]:
    """Every checked item under ``root``. Items marked ``"draft": true`` (made by
    ``python -m projector.bench draft``) are skipped until someone has corrected them."""
    root = Path(root)
    items: list[CorpusItem] = []
    errors: list[str] = []
    seen: set[str] = set()
    DRAFTS.clear()
    for path in sorted(root.glob(ITEM_GLOB)):
        try:
            if json.loads(path.read_text(encoding="utf-8")).get("draft"):
                DRAFTS.append(path)
                continue
        except json.JSONDecodeError as exc:
            errors.append(f"{path}: {exc}")
            continue
        try:
            item = load_item(path, root)
        except (CorpusError, json.JSONDecodeError) as exc:
            errors.append(str(exc))
            continue
        if item.id in seen:
            errors.append(f"{path}: duplicate id {item.id}")
            continue
        seen.add(item.id)
        if kind is None or item.kind == kind:
            items.append(item)
    if errors:
        raise CorpusError("\n".join(errors))
    return items
