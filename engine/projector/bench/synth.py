"""Synthetic speech for corpus items, so the audio path can be exercised before real recordings exist.

espeak-ng is robotic and has no Nigerian English voice: results on it say whether the
plumbing works, NOT how accurate recognition will be in church. Real recordings decide that.

For each item and voice this writes ``corpus/audio/synthetic/<id>@<voice>.wav`` and a matching
``<id>@<voice>.item.json`` (git-ignored, like all audio). Each transcript segment is spoken
starting at its original time; if speech runs long, later segments and labels shift to match.
"""

from __future__ import annotations

import json
import shutil
import subprocess
import tempfile
from pathlib import Path

import numpy as np

from projector.audio import SAMPLE_RATE, load_audio
from projector.bench.corpus import CorpusItem


def _say(text: str, voice: str, speed: int, tmp: Path) -> np.ndarray:
    wav = tmp / "s.wav"
    subprocess.run(["espeak-ng", "-v", voice, "-s", str(speed), "-w", str(wav), text], check=True, capture_output=True)
    return load_audio(wav)


def synthesize(items: list[CorpusItem], corpus_root: Path, voices: list[str], speed: int = 165) -> list[Path]:
    if not shutil.which("espeak-ng"):
        raise RuntimeError("espeak-ng is not installed")
    out_dir = corpus_root / "audio" / "synthetic"
    out_dir.mkdir(parents=True, exist_ok=True)
    written = []
    with tempfile.TemporaryDirectory() as td:
        tmp = Path(td)
        for item in items:
            src = json.loads(item.path.read_text(encoding="utf-8"))
            for voice in voices:
                pieces, segs, shift_at = [], [], []  # shift_at: (original t0, shift)
                cursor = 0.0
                shift = 0.0
                for seg in item.transcript:
                    start = seg.t0 + shift
                    if start > cursor:
                        pieces.append(np.zeros(int((start - cursor) * SAMPLE_RATE), np.float32))
                        cursor = start
                    speech = _say(seg.text, voice, speed, tmp)
                    dur = len(speech) / SAMPLE_RATE
                    pieces.append(speech)
                    segs.append({"t0": round(cursor, 3), "t1": round(cursor + dur, 3), "text": seg.text})
                    shift_at.append((seg.t0, seg.t1, cursor, cursor + dur))
                    cursor += dur
                    shift = max(shift, cursor - seg.t1)
                pieces.append(np.zeros(SAMPLE_RATE * 2, np.float32))

                def remap(t: float) -> float:
                    for o0, o1, n0, n1 in shift_at:  # label inside a segment: scale into the spoken span
                        if o0 <= t <= o1 + 0.5:
                            frac = min(1.0, (t - o0) / max(o1 - o0, 1e-6))
                            return round(n0 + frac * (n1 - n0), 3)
                    return round(t + shift, 3)

                vid = f"{item.id}@{voice}"
                wav = out_dir / f"{vid}.wav"
                pcm = (np.clip(np.concatenate(pieces), -1, 1) * 32767).astype("<i2")
                import wave

                with wave.open(str(wav), "wb") as w:
                    w.setnchannels(1)
                    w.setsampwidth(2)
                    w.setframerate(SAMPLE_RATE)
                    w.writeframes(pcm.tobytes())
                derived = dict(src)
                derived.update(
                    id=vid,
                    derived_from=item.id,
                    source=f"synthetic speech (espeak-ng, voice {voice}) of {item.id}",
                    audio=f"audio/synthetic/{vid}.wav",
                    tags={**src.get("tags", {}), "accent": f"espeak-{voice}"},
                    transcript=segs,
                    events=[{**e, "t": remap(float(e["t"]))} for e in src["events"]],
                )
                (out_dir / f"{vid}.item.json").write_text(json.dumps(derived, indent=2), encoding="utf-8")
                written.append(wav)
    return written
