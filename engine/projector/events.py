"""Shared event types passed between engine stages and used by the benchmark.

Scripture references use USFM book codes with dots: ``JHN.3.16``,
``ROM.8.28-30`` (verse range), ``ROM.8.38-9.2`` (across chapters) or ``PSA.23``
(whole chapter); see ``projector.bible.refs``.
Songs use ``song:<library-id>`` with an optional ``#<line>`` (``song:amazing-grace#3``).
"""

from __future__ import annotations

import re
from dataclasses import asdict, dataclass, field
from typing import Literal

EventType = Literal["verse", "song", "song_line", "suggestion"]
Mode = Literal["auto", "queue", "suggest"]

_SONG_RE = re.compile(r"^song:[a-z0-9][a-z0-9._-]*(#\d+)?$")


def normalize_ref(ref: str) -> str:
    """Canonical form for comparison: trimmed, book code upper-case."""
    ref = ref.strip()
    if ref.lower().startswith("song:"):
        return ref.lower()
    return ref.upper()


def is_valid_ref(ref: str) -> bool:
    from projector.bible.refs import Ref

    r = normalize_ref(ref)
    if _SONG_RE.match(r):
        return True
    try:
        Ref.parse(r)
    except (ValueError, KeyError):
        return False
    return True


@dataclass
class TranscriptSegment:
    """A piece of transcribed speech. Times are seconds from the start of the recording."""

    t0: float
    t1: float
    text: str
    final: bool = True
    available_at: float | None = None  # stream time the recogniser delivered it (audio runs)
    end_of_speech: bool = False  # the speaker paused after this


@dataclass
class DetectedEvent:
    """Something the engine wants to show (or suggest).

    ``t`` is the stream time (seconds) at which the engine emitted it, i.e. the
    end of the input it had seen plus its own processing time.
    """

    t: float
    type: EventType
    ref: str
    mode: Mode = "queue"
    confidence: float = 1.0
    translation: str | None = None
    meta: dict[str, object] = field(default_factory=dict)

    def to_dict(self) -> dict[str, object]:
        return asdict(self)

    @classmethod
    def from_dict(cls, d: dict[str, object]) -> "DetectedEvent":
        known = {k: d[k] for k in ("t", "type", "ref", "mode", "confidence", "translation", "meta") if k in d}
        return cls(**known)  # type: ignore[arg-type]
