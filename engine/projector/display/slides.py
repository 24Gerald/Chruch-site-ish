"""What the screen shows, as plain JSON-able data.

A slide is the *content*; the display page decides font size and how to split it
into pages, because only the page knows the real screen size and fonts.
"""

from __future__ import annotations

import itertools
from dataclasses import asdict, dataclass, field

_ids = itertools.count(1)


@dataclass
class Slide:
    kind: str  # "verse" | "text" | "song" (Phase 7)
    title: str  # what the reference line says: "John 3:16–18"
    verses: list[dict] = field(default_factory=list)  # [{"n": 16, "text": "..."}] (or lines for songs)
    translation: str = ""
    attribution: str = ""  # credit line a license requires
    ref: str = ""  # canonical reference, e.g. "JHN.3.16-18"
    note: str = ""  # e.g. "NIV not installed - showing KJV" (operator only, never on screen)
    source: str = ""  # who put it up: auto | operator | queue (for the service log; never on screen)
    confidence: float | None = None
    qid: int | None = None  # the queue item it came from, if any (service-log bookkeeping)
    ccli: str | None = None  # CCLI song number, for usage reporting (songs)
    id: int = field(default_factory=lambda: next(_ids))

    def to_dict(self) -> dict:
        return asdict(self)


def ref_title(ref) -> str:
    """How a reference is written for people: "John 3:16–18", "Psalm 23:1" (one psalm), "Psalms 1–2"."""
    from projector.bible.refs import Ref

    r = Ref.parse(ref) if isinstance(ref, str) else ref
    title = r.display()
    if r.book == "PSA" and r.end_chapter is None:
        title = title.replace("Psalms ", "Psalm ", 1)
    return title


def passage_slide(passage, meta=None, requested: str | None = None) -> Slide:
    """Slide for a Bible passage (``projector.bible.store.Passage``)."""
    title = ref_title(passage.ref)
    verses = [{"n": v, "c": c, "text": t} for c, v, t in passage.verses]
    note = ""
    if requested and requested.upper() != passage.translation:
        note = f"{requested.upper()} is not installed - showing {passage.translation}"
    if passage.missing:
        note = (note + "; " if note else "") + f"not in {passage.translation}: {', '.join(passage.missing)}"
    return Slide(
        kind="verse",
        title=title,
        verses=verses,
        translation=passage.translation,
        attribution=(meta.attribution if meta else "") or "",
        ref=str(passage.ref),
        note=note,
    )


def text_slide(title: str, text: str) -> Slide:
    """Free text (announcements, a typed verse, a song line) split into paragraphs."""
    paras = [p.strip() for p in text.split("\n\n") if p.strip()] or [text.strip()]
    return Slide(kind="text", title=title, verses=[{"n": None, "text": p} for p in paras])


def song_slide(song, church_ccli_licence: str = "", max_lines: int = 4) -> Slide:
    """A song as one slide whose pages are its sections in sung order (verse, chorus, verse...)."""
    pages = [{"n": sl["label"], "text": "\n".join(sl["lines"]), "section": sl["section"]} for sl in song.slides(max_lines)]
    return Slide(kind="song", title=song.title, verses=pages, attribution=song.credit(church_ccli_licence), ref=f"song:{song.id}", ccli=song.ccli_number)
