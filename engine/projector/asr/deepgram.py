"""Cloud recognition with Deepgram's live streaming API (optional).

Lower latency and often better on accented speech than a small local model, but
it needs internet, an API key and it sends the service audio to Deepgram. Off by
default; the engine falls back to local Whisper if the connection drops.

Keys are never stored in the repo: pass ``api_key`` or set ``DEEPGRAM_API_KEY``.
"""

from __future__ import annotations

import json
import os
import queue
import threading
from urllib.parse import urlencode

import numpy as np

from projector.asr.base import TranscriptUpdate, Word

URL = "wss://api.deepgram.com/v1/listen"


def build_url(keyterms: list[str] | None = None, model: str = "nova-3", language: str = "en") -> str:
    params: list[tuple[str, str]] = [
        ("model", model),
        ("language", language),
        ("encoding", "linear16"),
        ("sample_rate", "16000"),
        ("channels", "1"),
        ("interim_results", "true"),
        ("punctuate", "true"),
        ("smart_format", "true"),  # writes "John 3:16" instead of "john three sixteen"
        ("endpointing", "300"),
    ]
    for k in (keyterms or [])[:100]:
        params.append(("keyterm", k))
    return f"{URL}?{urlencode(params)}"


def parse_message(msg: dict, now: float, offset: float = 0.0) -> TranscriptUpdate | None:
    """Turn one Deepgram 'Results' message into a TranscriptUpdate."""
    if msg.get("type") != "Results":
        return None
    alts = msg.get("channel", {}).get("alternatives") or []
    if not alts:
        return None
    words = [
        Word(offset + float(w["start"]), offset + float(w["end"]), " " + (w.get("punctuated_word") or w["word"]), float(w.get("confidence", 1.0)))
        for w in alts[0].get("words", [])
    ]
    kind = "final" if msg.get("is_final") else "partial"
    return TranscriptUpdate(kind, words, now, meta={"speech_final": bool(msg.get("speech_final"))})


class DeepgramStreamer:
    """Same interface as LocalAgreementStreamer; talks to Deepgram over a WebSocket.

    Deepgram does its own end-pointing, so the pipeline sends it every frame
    (``wants_all_audio``), not just the frames our VAD calls speech.
    """

    wants_all_audio = True

    def __init__(self, api_key: str | None = None, keyterms: list[str] | None = None, model: str = "nova-3") -> None:
        self.api_key = api_key or os.environ.get("DEEPGRAM_API_KEY")
        if not self.api_key:
            raise RuntimeError("Deepgram needs an API key (DEEPGRAM_API_KEY)")
        self.url = build_url(keyterms, model)
        self._out: queue.Queue[TranscriptUpdate] = queue.Queue()
        self._ws = None
        self._last_t = 0.0
        self.offset = 0.0  # stream time at connection start

    def connect(self, t: float = 0.0) -> None:
        from websockets.sync.client import connect  # optional dependency

        self.offset = t
        self._ws = connect(self.url, additional_headers={"Authorization": f"Token {self.api_key}"})
        threading.Thread(target=self._reader, daemon=True).start()

    def _reader(self) -> None:
        for raw in self._ws:  # type: ignore[union-attr]
            upd = parse_message(json.loads(raw), self._last_t, self.offset)
            if upd:
                self._out.put(upd)

    def _drain(self) -> list[TranscriptUpdate]:
        out = []
        while not self._out.empty():
            out.append(self._out.get_nowait())
        return out

    def start_speech(self, t: float) -> None:
        if self._ws is None:
            self.connect(t)

    def feed(self, samples: np.ndarray, t: float) -> list[TranscriptUpdate]:
        self._last_t = t + len(samples) / 16000
        pcm = (np.clip(samples, -1, 1) * 32767).astype("<i2").tobytes()
        self._ws.send(pcm)  # type: ignore[union-attr]
        return self._drain()

    def end_speech(self, t: float) -> list[TranscriptUpdate]:
        if self._ws is not None:
            self._ws.send(json.dumps({"type": "Finalize"}))  # flush what it has
        return self._drain()

    def close(self) -> None:
        if self._ws is not None:
            self._ws.send(json.dumps({"type": "CloseStream"}))
            self._ws.close()
            self._ws = None
