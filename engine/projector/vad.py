"""Voice activity detection: decides when someone is speaking or singing.

Two detectors with the same interface (``prob(frame) -> 0..1``):

* ``SileroVAD``  - neural, robust to music and room noise; uses the model file that
  ships inside faster-whisper (no download). Default.
* ``EnergyVAD``  - level above an adaptive noise floor; no dependencies, fine on a
  clean mixer feed, fooled by loud music.

``SpeechGate`` turns per-frame probabilities into speech start / end events with
hysteresis, a minimum speech length, an end-of-speech silence and a pre-roll so
the first syllable isn't lost.
"""

from __future__ import annotations

from collections import deque
from dataclasses import dataclass
from typing import Literal, Protocol

import numpy as np

from projector.audio import FRAME_S, FRAME_SAMPLES, Frame, rms_dbfs


class VAD(Protocol):
    def prob(self, frame: Frame) -> float: ...

    def reset(self) -> None: ...


class EnergyVAD:
    def __init__(self, margin_db: float = 12.0, floor_db: float = -60.0, adapt: float = 0.02) -> None:
        self.margin_db = margin_db
        self.initial_floor = floor_db
        self.adapt = adapt
        self.reset()

    def reset(self) -> None:
        self.floor = self.initial_floor

    def prob(self, frame: Frame) -> float:
        level = rms_dbfs(frame.samples)
        # Floor follows quiet frames quickly and loud frames very slowly.
        rate = self.adapt if level < self.floor + self.margin_db else self.adapt * 0.05
        self.floor += rate * (level - self.floor)
        above = level - (self.floor + self.margin_db)
        return float(1 / (1 + np.exp(-above / 2)))


class SileroVAD:
    """Stateful Silero v6 (the copy bundled with faster-whisper), one 512-sample frame at a time."""

    CONTEXT = 64

    def __init__(self, model_path: str | None = None) -> None:
        import onnxruntime

        if model_path is None:
            from faster_whisper.utils import get_assets_path
            import os

            model_path = os.path.join(get_assets_path(), "silero_vad_v6.onnx")
        opts = onnxruntime.SessionOptions()
        opts.inter_op_num_threads = 1
        opts.intra_op_num_threads = 1
        opts.log_severity_level = 4
        self.session = onnxruntime.InferenceSession(model_path, providers=["CPUExecutionProvider"], sess_options=opts)
        self.reset()

    def reset(self) -> None:
        self.h = np.zeros((1, 1, 128), dtype=np.float32)
        self.c = np.zeros((1, 1, 128), dtype=np.float32)
        self.context = np.zeros(self.CONTEXT, dtype=np.float32)

    def prob(self, frame: Frame) -> float:
        x = frame.samples.astype(np.float32, copy=False)
        assert len(x) == FRAME_SAMPLES
        inp = np.concatenate([self.context, x])[None, :]
        out, self.h, self.c = self.session.run(None, {"input": inp, "h": self.h, "c": self.c})
        self.context = x[-self.CONTEXT :].copy()
        return float(out.reshape(-1)[0])


def default_vad() -> VAD:
    try:
        return SileroVAD()
    except Exception:  # onnxruntime / faster-whisper missing
        return EnergyVAD()


GateEvent = Literal["start", "end"]


@dataclass
class GateResult:
    frames: list[Frame]  # frames to pass on (pre-roll included on start)
    speaking: bool
    event: GateEvent | None = None


class SpeechGate:
    def __init__(
        self,
        vad: VAD,
        on_threshold: float = 0.5,
        off_threshold: float = 0.35,
        min_speech_s: float = 0.1,
        end_silence_s: float = 0.6,
        preroll_s: float = 0.3,
    ) -> None:
        self.vad = vad
        self.on, self.off = on_threshold, off_threshold
        self.min_speech = max(1, round(min_speech_s / FRAME_S))
        self.end_silence = max(1, round(end_silence_s / FRAME_S))
        self.preroll: deque[Frame] = deque(maxlen=max(1, round(preroll_s / FRAME_S)))
        self.reset()

    def reset(self) -> None:
        self.vad.reset()
        self.speaking = False
        self._run = 0  # consecutive speech frames while idle / silence frames while speaking
        self.preroll.clear()
        self.last_prob = 0.0

    def push(self, frame: Frame) -> GateResult:
        p = self.vad.prob(frame)
        self.last_prob = p
        if not self.speaking:
            self.preroll.append(frame)
            self._run = self._run + 1 if p >= self.on else 0
            if self._run >= self.min_speech:
                self.speaking, self._run = True, 0
                frames = list(self.preroll)
                self.preroll.clear()
                return GateResult(frames, True, "start")
            return GateResult([], False)
        self._run = self._run + 1 if p < self.off else 0
        if self._run >= self.end_silence:
            self.speaking, self._run = False, 0
            return GateResult([frame], False, "end")
        return GateResult([frame], True)
