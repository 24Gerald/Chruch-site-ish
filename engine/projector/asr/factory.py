"""Build a recogniser from simple settings (used by the CLIs and, later, the app config)."""

from __future__ import annotations

from projector.asr.biasing import bias_prompt, keyterms
from projector.asr.streaming import LocalAgreementStreamer


def make_recognizer(engine: str = "whisper", model: str = "base.en", bias: bool = True, extra_terms: list[str] | None = None, step_s: float = 0.5, **kw):
    if engine == "whisper":
        from projector.asr.whisper import FasterWhisperBackend

        backend = FasterWhisperBackend(model=model, **kw)
        return LocalAgreementStreamer(backend, step_s=step_s, prompt=bias_prompt(extra_terms) if bias else None)
    if engine == "deepgram":
        from projector.asr.deepgram import DeepgramStreamer

        return DeepgramStreamer(keyterms=keyterms(extra_terms) if bias else None)
    raise ValueError(f"unknown engine {engine!r} (whisper | deepgram)")
