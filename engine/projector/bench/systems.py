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
    r"(?:chapter\s+)?" + _NUM + r"(?:\s*[:.,]\s*|\s+(?:verse\s+)?)" + _NUM + r"\b",
    re.IGNORECASE,
)


class NaiveRegexDetector:
    """Placeholder baseline: 'John 3:16' / 'Romans chapter 8 verse 28', digits only.

    It ignores number words, chapter context ("verse 5"), ranges and translation
    calls on purpose; the Phase 3 parser has to beat it on the corpus.
    """

    def reset(self) -> None:
        pass

    def feed(self, segment: TranscriptSegment) -> list[DetectedEvent]:
        out = []
        for m in _NAIVE_RE.finditer(segment.text):
            book = _NAIVE_BOOKS[m.group(1).lower()]
            out.append(
                DetectedEvent(t=segment.t1, type="verse", ref=f"{book}.{m.group(2)}.{m.group(3)}", mode="queue")
            )
        return out


SYSTEMS: dict[str, Callable[[], Detector]] = {
    "null": NullDetector,
    "naive": NaiveRegexDetector,
}
