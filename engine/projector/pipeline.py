"""Audio -> VAD -> streaming recogniser -> transcript updates, with latency traces.

Two clocks:

* live (``simulate=False``): an update's ``emitted_at`` is the real time since the
  stream started, so latency includes everything the PC actually did.
* replay (``simulate=True``): files are processed as fast as possible, and a
  virtual clock adds each decode's measured time on top of the audio position. That
  gives the latency a live run on this machine would have had (including falling
  behind if decoding is slower than real time), without waiting in real time.
"""

from __future__ import annotations

import time
from dataclasses import dataclass, field
from typing import Callable, Iterable, Iterator

from projector.asr.base import StreamingRecognizer, TranscriptUpdate, join_words
from projector.asr.biasing import BookNameCorrector
from projector.audio import Frame
from projector.latency import LatencyRecorder, Stage
from projector.vad import VAD, SpeechGate, default_vad


@dataclass
class PipelineStats:
    audio_s: float = 0.0
    decode_s: float = 0.0
    speech_segments: int = 0
    finals: list[TranscriptUpdate] = field(default_factory=list)

    @property
    def realtime_factor(self) -> float:
        """Decode time / audio time. Must stay well under 1 to keep up live."""
        return self.decode_s / self.audio_s if self.audio_s else 0.0

    @property
    def text(self) -> str:
        return " ".join(join_words(u.words) for u in self.finals)


class Pipeline:
    def __init__(
        self,
        recognizer: StreamingRecognizer,
        vad: VAD | None = None,
        recorder: LatencyRecorder | None = None,
        corrector: BookNameCorrector | None = None,
        simulate: bool = True,
        on_update: Callable[[TranscriptUpdate], None] | None = None,
        end_silence_s: float = 0.6,
        fixed_decode_s: float | None = None,
    ) -> None:
        self.recognizer = recognizer
        self.gate = SpeechGate(vad or default_vad(), end_silence_s=end_silence_s)
        self.recorder = recorder or LatencyRecorder()
        self.corrector = corrector
        self.simulate = simulate
        self.on_update = on_update
        self.fixed_decode_s = fixed_decode_s  # replay only: pretend every decode took this long
        self.stats = PipelineStats()
        self._n = 0

    def _clock(self, frame: Frame) -> float:
        if self.simulate:
            self._vclock = max(self._vclock, frame.t_end)
            return self._vclock
        return time.perf_counter() - self._wall0

    def _emit(self, updates: list[TranscriptUpdate], frame: Frame, decode_s: float) -> Iterator[TranscriptUpdate]:
        if self.simulate and decode_s:
            self._vclock = max(self._vclock, frame.t_end) + decode_s
        now = self._clock(frame)
        for u in updates:
            u.emitted_at = now
            if self.corrector and u.words:
                fixed, fixes = self.corrector.correct(u.text)
                if fixes:
                    u.meta["corrected_text"] = fixed
                    u.meta["corrections"] = fixes
            if u.words:
                stage = Stage.ASR_FINAL if u.kind == "final" else Stage.ASR_PARTIAL
                self._n += 1
                tr = self.recorder.start(f"asr-{self._n}", kind="asr", origin_ns=0)
                tr.mark(stage, at_ns=int(max(0.0, now - u.t1) * 1e9))
                tr.meta = {"kind": u.kind, "text": u.text[-80:]}
                self.recorder.finish(tr)
            if u.kind == "final" and u.words:
                self.stats.finals.append(u)
            if self.on_update:
                self.on_update(u)
            yield u

    def _call(self, fn, *args) -> tuple[list[TranscriptUpdate], float]:
        t0 = time.perf_counter()
        out = fn(*args)
        dt = (self.fixed_decode_s if self.fixed_decode_s is not None else time.perf_counter() - t0) if out else 0.0
        self.stats.decode_s += time.perf_counter() - t0
        return out, dt

    def run(self, frames: Iterable[Frame]) -> Iterator[TranscriptUpdate]:
        self._vclock = 0.0
        self._wall0 = time.perf_counter()
        all_audio = getattr(self.recognizer, "wants_all_audio", False)
        last: Frame | None = None
        for frame in frames:
            last = frame
            self.stats.audio_s = frame.t_end
            g = self.gate.push(frame)
            if g.event == "start":
                self.stats.speech_segments += 1
                self.recognizer.start_speech(g.frames[0].t)
            if all_audio:
                todo = [frame]
            else:
                todo = g.frames if (g.speaking or g.event == "end") else []
            for f in todo:
                ups, dt = self._call(self.recognizer.feed, f.samples, f.t)
                yield from self._emit(ups, frame, dt)
            if g.event == "end":
                ups, dt = self._call(self.recognizer.end_speech, frame.t_end)
                yield from self._emit(ups, frame, dt)
        if last is not None and self.gate.speaking:
            ups, dt = self._call(self.recognizer.end_speech, last.t_end)
            yield from self._emit(ups, last, dt)

    def latency_summary(self) -> dict[str, object]:
        return self.recorder.summary(kind="asr")
