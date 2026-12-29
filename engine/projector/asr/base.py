"""Types shared by all speech recognisers."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Literal, Protocol

import numpy as np


@dataclass
class Word:
    start: float  # seconds, stream time
    end: float
    text: str  # as the recogniser wrote it: leading space starts a new word, none = continues the previous one
    prob: float = 1.0

    @property
    def norm(self) -> str:
        return "".join(ch for ch in self.text.lower() if ch.isalnum() or ch == "'")


def join_words(words: list[Word]) -> str:
    """Words carry their own leading space (Whisper style); pieces without one ("." , ":16")
    attach to the previous word."""
    return "".join(w.text for w in words).strip()


@dataclass
class TranscriptUpdate:
    """What the recogniser has heard.

    ``final``: these words are settled and won't change. ``partial``: the current
    best guess for words after the last final; replaced by the next update.
    """

    kind: Literal["partial", "final"]
    words: list[Word]
    emitted_at: float  # stream time when this update became available
    decode_ms: float = 0.0
    meta: dict[str, object] = field(default_factory=dict)

    @property
    def text(self) -> str:
        return join_words(self.words)

    @property
    def t0(self) -> float:
        return self.words[0].start if self.words else self.emitted_at

    @property
    def t1(self) -> float:
        return self.words[-1].end if self.words else self.emitted_at


class AsrBackend(Protocol):
    """Batch recogniser: transcribe a short buffer (<= ~30 s) of 16 kHz mono audio.

    Returns words with times relative to the start of ``audio``.
    """

    name: str

    def transcribe(self, audio: np.ndarray, prompt: str | None = None, hotwords: str | None = None) -> list[Word]: ...


class StreamingRecognizer(Protocol):
    """Anything that takes frames and gives transcript updates (local streamer, Deepgram)."""

    def start_speech(self, t: float) -> None: ...

    def feed(self, samples: np.ndarray, t: float) -> list[TranscriptUpdate]: ...

    def end_speech(self, t: float) -> list[TranscriptUpdate]: ...
