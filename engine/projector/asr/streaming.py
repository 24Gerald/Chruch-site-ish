"""Streaming on top of a batch recogniser (Whisper), using "local agreement".

Every ``step_s`` of new speech the whole current buffer is transcribed again.
If one pass takes longer than that (slow PC, big model), the step stretches to
``1.2 x`` the last pass time so recognition never falls behind the live audio.

Each pass re-hears words we already committed. We find where they end by
aligning the *text* of the new pass against the committed words still in the
buffer (word times are only estimates, so they can't be trusted for this).
Of the words after that point, those two consecutive passes agree on are
committed as ``final``; the rest is sent as ``partial``.

The buffer is cut only at the end of a committed sentence (Whisper's segment
times are reliable there), or at a hard limit if nobody pauses. At the end of a
speech segment everything left is committed.

Based on Macháček et al., "Turning Whisper into Real-Time Transcription System" (2023).
"""

from __future__ import annotations

import time

import numpy as np

from projector.asr.base import AsrBackend, TranscriptUpdate, Word
from projector.asr.wer import edit_distance
from projector.audio import SAMPLE_RATE

_SENTENCE_END = (".", "?", "!")


def _agree(a: list[Word], b: list[Word]) -> int:
    n = 0
    for x, y in zip(a, b):
        if x.norm != y.norm:
            break
        n += 1
    return n


def align_committed(committed: list[Word], hyp: list[Word], slack: int = 4) -> int:
    """Index in ``hyp`` just after the words that re-say ``committed``."""
    if not committed:
        return 0
    c = [w.norm for w in committed if w.norm]
    h = [w.norm for w in hyp]
    best_k, best = 0, None
    for k in range(max(0, len(c) - slack), min(len(h), len(c) + slack) + 1):
        cost = edit_distance(c, [x for x in h[:k] if x])
        key = (cost, abs(k - len(c)))
        if best is None or key < best:
            best_k, best = k, key
    return best_k


def strip_loops(words: list[Word], max_n: int = 6, repeats: int = 4) -> list[Word]:
    """Cut a hypothesis where Whisper got stuck repeating itself ("13-4, 13-4, 13-4, ...").

    Only a repeat that runs on to the end of the hypothesis counts: real speech and
    songs repeat too ("Holy, holy, holy, Lord God Almighty"), but then move on.
    """
    norms = [w.norm for w in words]
    for i in range(len(norms)):
        for n in range(1, max_n + 1):
            chunk = norms[i : i + n]
            if len(chunk) < n or not any(chunk):
                continue
            r = 1
            while norms[i + r * n : i + (r + 1) * n] == chunk:
                r += 1
            tail = norms[i + r * n :]
            if r >= repeats and tail == chunk[: len(tail)]:
                return words[: i + n]
    return words


class LocalAgreementStreamer:
    def __init__(
        self,
        backend: AsrBackend,
        step_s: float = 0.5,
        max_buffer_s: float = 12.0,
        hard_max_buffer_s: float = 25.0,
        prompt: str | None = None,
        hotwords: str | None = None,
        context_chars: int = 200,
        fixed_step_s: float | None = None,
    ) -> None:
        self.backend = backend
        self.step_s = step_s
        self.max_buffer_s = max_buffer_s
        self.hard_max_buffer_s = hard_max_buffer_s
        self.bias_prompt = prompt
        self.hotwords = hotwords
        self.context_chars = context_chars
        self.fixed_step_s = fixed_step_s  # benchmarks: same step every time, for repeatable runs
        self.committed: list[Word] = []
        self.effective_step_s = step_s
        self._reset_buffer(0.0)

    # ----------------------------------------------------------- buffer
    def _reset_buffer(self, t: float) -> None:
        self.buffer = np.zeros(0, dtype=np.float32)
        self.buffer_t0 = t
        self.in_buffer: list[Word] = []  # committed words whose audio is still in the buffer
        self.prev: list[Word] = []
        self._since_decode = 0.0

    @property
    def buffer_s(self) -> float:
        return len(self.buffer) / SAMPLE_RATE

    def _prompt(self) -> str | None:
        # Context = what was said before the buffer starts (not what's in it: that would be said twice).
        before = self.committed[: len(self.committed) - len(self.in_buffer)]
        ctx = "".join(w.text for w in before[-60:]).strip()[-self.context_chars :]
        parts = [p for p in (self.bias_prompt, ctx) if p]
        return " ".join(parts) or None

    def _decode(self) -> tuple[list[Word], float]:
        t0 = time.perf_counter()
        words = self.backend.transcribe(self.buffer, prompt=self._prompt(), hotwords=self.hotwords)
        ms = (time.perf_counter() - t0) * 1000
        self.effective_step_s = self.fixed_step_s or max(self.step_s, 1.2 * ms / 1000)
        hyp = strip_loops([Word(w.start + self.buffer_t0, w.end + self.buffer_t0, w.text, w.prob) for w in words])
        if not self.in_buffer:
            hyp = hyp[self._echo_len(hyp) :]
        return hyp[align_committed(self.in_buffer, hyp) :], ms

    def _echo_len(self, hyp: list[Word]) -> int:
        """Whisper sometimes starts a new stretch of speech by repeating the end of its prompt
        ("...verse 11." then "verse 11 for I know"). Drop a start that copies the last words said."""
        tail = [w.norm for w in self.committed[-12:] if w.norm]
        h = [w.norm for w in hyp]
        best = 0
        for n in range(min(len(h), len(tail)), 0, -1):
            chunk = h[:n]
            if any(tail[i : i + n] == chunk for i in range(len(tail) - n + 1)) and (n >= 2 or tail[-1:] == chunk):
                best = n
                break
        return best

    def _commit(self, words: list[Word]) -> None:
        self.committed.extend(words)
        self.in_buffer.extend(words)

    def _trim(self) -> None:
        if self.buffer_s <= self.max_buffer_s:
            return
        cut_i = None
        for i in range(len(self.in_buffer) - 1, -1, -1):
            if self.in_buffer[i].text.rstrip().endswith(_SENTENCE_END):
                cut_i = i
                break
        if cut_i is None and self.buffer_s > self.hard_max_buffer_s and self.in_buffer:
            cut_i = len(self.in_buffer) - 1  # nobody paused: cut at the last committed word
        if cut_i is None:
            return
        cut_t = self.in_buffer[cut_i].end
        cut = int((cut_t - self.buffer_t0) * SAMPLE_RATE)
        if 0 < cut < len(self.buffer):
            self.buffer = self.buffer[cut:]
            self.buffer_t0 = cut_t
            self.in_buffer = self.in_buffer[cut_i + 1 :]

    # ----------------------------------------------------------- API
    def start_speech(self, t: float) -> None:
        self._reset_buffer(t)

    def feed(self, samples: np.ndarray, t: float) -> list[TranscriptUpdate]:
        if not len(self.buffer):
            self.buffer_t0 = t
        self.buffer = np.concatenate([self.buffer, samples.astype(np.float32, copy=False)])
        self._since_decode += len(samples) / SAMPLE_RATE
        if self._since_decode < self.effective_step_s:
            return []
        self._since_decode = 0.0
        now = self.buffer_t0 + self.buffer_s
        new, ms = self._decode()
        n = _agree(self.prev, new)
        stable, rest = new[:n], new[n:]
        out = []
        if stable:
            self._commit(stable)
            out.append(TranscriptUpdate("final", stable, now, ms))
        self.prev = rest
        out.append(TranscriptUpdate("partial", rest, now, ms))
        self._trim()
        return out

    def end_speech(self, t: float) -> list[TranscriptUpdate]:
        out = []
        if len(self.buffer):
            now = self.buffer_t0 + self.buffer_s
            new, ms = self._decode()
            if new:
                self._commit(new)
                out.append(TranscriptUpdate("final", new, now, ms, {"end_of_speech": True}))
            out.append(TranscriptUpdate("partial", [], now, ms))
        self._reset_buffer(t)
        return out
