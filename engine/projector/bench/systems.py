"""Detectors the benchmark can run.

A detector sees transcript segments one at a time, in stream order, and returns
any events it wants to emit. Real detectors arrive in Phase 3 (references),
Phase 7 (songs) and Phase 8 (suggestions); register them in ``SYSTEMS``.
"""

from __future__ import annotations

import re
from typing import Callable, Protocol

from projector.events import DetectedEvent, TranscriptSegment


class Detector(Protocol):
    def reset(self) -> None: ...

    def feed(self, segment: TranscriptSegment) -> list[DetectedEvent]: ...


class NullDetector:
    """Never detects anything. Gives the floor of the scoreboard."""

    def reset(self) -> None:
        pass

    def feed(self, segment: TranscriptSegment) -> list[DetectedEvent]:
        return []


# A handful of books, only so the harness has something to score end to end.
# The real alias dictionary (all 66 books, spoken variants, accents) is Phase 1.
_NAIVE_BOOKS = {
    "genesis": "GEN",
    "exodus": "EXO",
    "psalm": "PSA",
    "psalms": "PSA",
    "proverbs": "PRO",
    "isaiah": "ISA",
    "matthew": "MAT",
    "mark": "MRK",
    "luke": "LUK",
    "john": "JHN",
    "acts": "ACT",
    "romans": "ROM",
    "ephesians": "EPH",
    "philippians": "PHP",
    "hebrews": "HEB",
}
_NUM = r"(\d+)"
_NAIVE_RE = re.compile(
    r"\b(" + "|".join(sorted(_NAIVE_BOOKS, key=len, reverse=True)) + r")\s+"
    r"(?:chapter\s+)?" + _NUM + r"(?:\s*[:.,-]\s*|,?\s+(?:verse\s+)?)" + _NUM + r"\b",
    re.IGNORECASE,
)


class NaiveRegexDetector:
    """Placeholder baseline: 'John 3:16' / 'Romans chapter 8 verse 28', digits only.

    It ignores number words, chapter context ("verse 5"), ranges and translation
    calls on purpose; the Phase 3 parser has to beat it on the corpus.

    Speech recognition delivers text a few words at a time, so it keeps a rolling
    window of recent text and reports each match once, when it completes.
    """

    WINDOW = 160

    def reset(self) -> None:
        self.buf = ""

    def feed(self, segment: TranscriptSegment) -> list[DetectedEvent]:
        if not segment.final:
            return []
        old_len = len(self.buf)
        self.buf = (self.buf + " " + segment.text.strip()).strip()
        out = []
        for m in _NAIVE_RE.finditer(self.buf):
            if m.end() <= old_len:
                continue  # already reported
            book = _NAIVE_BOOKS[m.group(1).lower()]
            out.append(DetectedEvent(t=segment.t1, type="verse", ref=f"{book}.{m.group(2)}.{m.group(3)}", mode="queue"))
        if len(self.buf) > self.WINDOW:
            self.buf = self.buf[-self.WINDOW :]
        return out


def _parser() -> Detector:
    from projector.detect.detector import ReferenceDetector

    return ReferenceDetector()


BENCH_LINES_PER_SLIDE = 2  # song_line labels in the corpus assume 2-line slides


def _songs() -> Detector:
    from projector.detect.songs import SongDetector
    from projector.songs.library import SongLibrary

    return SongDetector(list(SongLibrary.load().songs.values()), lines_per_slide=BENCH_LINES_PER_SLIDE)


class Combined:
    """Several detectors on the same transcript (what the live engine does)."""

    def __init__(self, *parts: Detector) -> None:
        self.parts = parts

    def reset(self) -> None:
        for p in self.parts:
            p.reset()

    def feed(self, segment: TranscriptSegment) -> list[DetectedEvent]:
        out: list[DetectedEvent] = []
        for p in self.parts:
            evs = p.feed(segment)
            for e in evs:  # as in the live engine: a verse called by name is not also suggested
                if e.type == "verse":
                    for q in self.parts:
                        if hasattr(q, "note_shown"):
                            q.note_shown(e.ref, e.t)
            out += evs
        return out


def make_suggester(lexical_only: bool = False):
    """Suggester with the meaning index if it has been built (python -m projector.suggest build),
    otherwise word overlap only."""
    from projector.bible.store import BibleStore
    from projector.suggest.suggester import Suggester
    from projector.suggest.vectors import Embedder, VerseVectors

    store = BibleStore.load_default()
    vectors = None if lexical_only else VerseVectors.load()
    embedder = None
    if vectors is not None:
        try:
            embedder = Embedder(vectors.model)
        except Exception:
            vectors = None
    return Suggester(store, vectors, embedder)


SYSTEMS: dict[str, Callable[[], Detector]] = {
    "null": NullDetector,
    "naive": NaiveRegexDetector,
    "parser": _parser,  # Phase 3 reference detector
    "songs": _songs,  # Phase 7 song recognition + following
    "suggest": make_suggester,  # Phase 8 scripture suggestions
    "suggest-words": lambda: make_suggester(lexical_only=True),
    "all": lambda: Combined(_parser(), _songs(), make_suggester()),
}
