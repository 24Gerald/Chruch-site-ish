"""Local recognition with faster-whisper (CTranslate2). Runs offline on CPU or NVIDIA GPU.

Model sizes to try, fastest first: ``tiny.en``, ``base.en``, ``small.en``,
``distil-small.en``, ``medium.en``, ``large-v3-turbo``. On a typical church
Windows PC without a GPU, ``base.en`` / ``small.en`` with int8 keep up in real
time; with an NVIDIA GPU use ``large-v3-turbo`` (float16). Measure with
``python -m projector.asr bench``.

Models: ``python -m projector.asr download base.en small.en`` saves them in
``data/models/<name>/`` (a plain folder: it can be copied to an offline church PC on a
USB stick). A model found there is loaded without touching the internet; otherwise it is
downloaded from Hugging Face on first use.
"""

from __future__ import annotations

from pathlib import Path

import numpy as np

from projector.asr.base import Word

MODELS_DIR = Path(__file__).resolve().parents[3] / "data" / "models"


def local_model(name: str) -> Path | None:
    p = MODELS_DIR / name
    return p if (p / "model.bin").exists() else None


def download(name: str) -> Path:
    """Save a model in data/models/<name>. Uses the Hugging Face cache if the download fails."""
    import shutil

    from faster_whisper.utils import download_model

    out = MODELS_DIR / name
    out.mkdir(parents=True, exist_ok=True)
    try:
        download_model(name, output_dir=str(out))
    except Exception as exc:
        try:
            cached = Path(download_model(name, local_files_only=True))
        except Exception:
            raise RuntimeError(f"can't download {name} ({exc.__class__.__name__}) and it isn't in the local cache") from exc
        for f in cached.iterdir():
            shutil.copy2(f, out / f.name)  # follows the cache's symlinks
    if not (out / "model.bin").exists():
        raise RuntimeError(f"{name}: model.bin missing in {out}")
    return out


class FasterWhisperBackend:
    def __init__(
        self,
        model: str = "base.en",
        device: str = "auto",
        compute_type: str = "default",
        language: str = "en",
        beam_size: int = 1,
        cpu_threads: int = 0,
        download_root: str | None = None,
        word_timestamps: bool = False,
    ) -> None:
        from faster_whisper import WhisperModel

        if compute_type == "default":
            compute_type = "int8" if device in ("cpu", "auto") else "float16"
        local = local_model(model) if download_root is None else None
        if local is not None:
            self.model = WhisperModel(str(local), device=device, compute_type=compute_type, cpu_threads=cpu_threads, local_files_only=True)
        else:
            self.model = WhisperModel(model, device=device, compute_type=compute_type, cpu_threads=cpu_threads, download_root=download_root)
        self.name = f"whisper:{model}"
        self.language = language
        self.beam_size = beam_size
        # Whisper's word alignment is ~10x slower on CPU once a prompt is used; by default
        # we estimate word times from the segment times instead (good enough for streaming).
        self.word_timestamps = word_timestamps

    def transcribe(self, audio: np.ndarray, prompt: str | None = None, hotwords: str | None = None) -> list[Word]:
        segments, _ = self.model.transcribe(
            audio,
            language=self.language,
            beam_size=self.beam_size,
            word_timestamps=self.word_timestamps,
            initial_prompt=prompt,
            hotwords=hotwords if not prompt else None,  # faster-whisper ignores hotwords when a prompt is given
            condition_on_previous_text=False,
            vad_filter=False,  # we gate with our own VAD
            temperature=0.0,
        )
        words: list[Word] = []
        for seg in segments:
            if seg.no_speech_prob > 0.6 and seg.avg_logprob < -1.0:
                continue  # likely hallucination on music / silence
            if seg.words:
                words += [Word(float(w.start), float(w.end), w.word, float(w.probability)) for w in seg.words]
            else:
                words += split_segment(seg.text, float(seg.start), float(seg.end), float(np.exp(seg.avg_logprob)))
        return words


def split_segment(text: str, start: float, end: float, prob: float = 1.0) -> list[Word]:
    """Spread a segment's time over its words in proportion to their length.

    Pieces keep their leading space, the way Whisper writes words, so "3" + ":16" stays "3:16".
    """
    import re

    pieces = re.findall(r"\s*\S+", text)
    total = sum(len(p.strip()) + 1 for p in pieces) or 1
    out, t = [], start
    for p in pieces:
        dt = (end - start) * (len(p.strip()) + 1) / total
        out.append(Word(t, t + dt, p if p.startswith(" ") else " " + p, prob))
        t += dt
    return out
