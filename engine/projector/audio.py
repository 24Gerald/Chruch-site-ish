"""Audio input: live devices, files and arrays, all delivered as 16 kHz mono frames.

Every source yields ``Frame`` objects of ``FRAME_SAMPLES`` float32 samples in
[-1, 1], stamped with their stream time in seconds. 512 samples (32 ms) is what
the Silero VAD expects, and short enough to keep capture latency low.

The best input in a church is the mixer: a pre-fader aux or a direct out of
the pastor's mic (sermons) or the vocal bus (worship). Many USB mixers and
interfaces present many channels; pick one with ``channel=``.
"""

from __future__ import annotations

import queue
import shutil
import subprocess
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Iterator, Protocol

import numpy as np

SAMPLE_RATE = 16_000
FRAME_SAMPLES = 512
FRAME_S = FRAME_SAMPLES / SAMPLE_RATE


@dataclass
class Frame:
    t: float  # stream time of the first sample, seconds
    samples: np.ndarray  # float32, shape (FRAME_SAMPLES,)

    @property
    def t_end(self) -> float:
        return self.t + len(self.samples) / SAMPLE_RATE


class AudioSource(Protocol):
    def frames(self) -> Iterator[Frame]: ...


def rms_dbfs(x: np.ndarray) -> float:
    """Level in dBFS (0 = full scale). Used by the VAD and the console's level meter."""
    rms = float(np.sqrt(np.mean(np.square(x, dtype=np.float64)))) if len(x) else 0.0
    return 20 * np.log10(max(rms, 1e-10))


def resample(x: np.ndarray, sr_in: int, sr_out: int = SAMPLE_RATE) -> np.ndarray:
    if sr_in == sr_out:
        return x.astype(np.float32, copy=False)
    try:
        from math import gcd

        from scipy.signal import resample_poly

        g = gcd(sr_in, sr_out)
        return resample_poly(x, sr_out // g, sr_in // g).astype(np.float32)
    except ImportError:  # good enough for speech
        n = int(round(len(x) * sr_out / sr_in))
        return np.interp(np.linspace(0, len(x) - 1, n), np.arange(len(x)), x).astype(np.float32)


class _Framer:
    """Cuts an arbitrary-length sample stream into fixed frames."""

    def __init__(self) -> None:
        self._buf = np.zeros(0, dtype=np.float32)
        self._t = 0.0

    def push(self, x: np.ndarray) -> Iterator[Frame]:
        self._buf = np.concatenate([self._buf, x.astype(np.float32, copy=False)])
        while len(self._buf) >= FRAME_SAMPLES:
            yield Frame(self._t, self._buf[:FRAME_SAMPLES].copy())
            self._buf = self._buf[FRAME_SAMPLES:]
            self._t += FRAME_S

    def flush(self) -> Iterator[Frame]:
        if len(self._buf):
            pad = np.zeros(FRAME_SAMPLES - len(self._buf), dtype=np.float32)
            yield Frame(self._t, np.concatenate([self._buf, pad]))
            self._buf = np.zeros(0, dtype=np.float32)


class ArraySource:
    """Frames from a numpy array (tests, pre-loaded clips)."""

    def __init__(self, samples: np.ndarray, sample_rate: int = SAMPLE_RATE) -> None:
        self.samples = resample(np.asarray(samples, dtype=np.float32), sample_rate)

    def frames(self) -> Iterator[Frame]:
        f = _Framer()
        yield from f.push(self.samples)
        yield from f.flush()


def _load_wav(path: Path, start_s: float, duration_s: float | None) -> np.ndarray:
    import wave

    with wave.open(str(path)) as w:
        sr, ch, width = w.getframerate(), w.getnchannels(), w.getsampwidth()
        w.setpos(min(w.getnframes(), int(start_s * sr)))
        n = w.getnframes() - w.tell() if duration_s is None else int(duration_s * sr)
        raw = w.readframes(n)
    if width == 2:
        x = np.frombuffer(raw, dtype="<i2").astype(np.float32) / 32768.0
    elif width == 4:
        x = np.frombuffer(raw, dtype="<i4").astype(np.float32) / 2147483648.0
    elif width == 1:
        x = (np.frombuffer(raw, dtype=np.uint8).astype(np.float32) - 128) / 128.0
    else:
        raise ValueError(f"{path}: {8 * width}-bit WAV not supported")
    if ch > 1:
        x = x.reshape(-1, ch).mean(axis=1)
    return resample(x, sr)


def load_audio(path: str | Path, start_s: float = 0.0, duration_s: float | None = None) -> np.ndarray:
    """Decode to 16 kHz mono float32. Plain WAV files need nothing extra; other formats need ffmpeg."""
    path = Path(path)
    if path.suffix.lower() == ".wav":
        try:
            return _load_wav(path, start_s, duration_s)
        except Exception:  # unusual WAV (float, compressed): let ffmpeg try
            pass
    ffmpeg = shutil.which("ffmpeg")
    if not ffmpeg:
        raise RuntimeError(f"ffmpeg is needed to read {path.suffix} files (install: winget install Gyan.FFmpeg)")
    cmd = [ffmpeg, "-nostdin", "-v", "error", "-ss", str(start_s)]
    if duration_s:
        cmd += ["-t", str(duration_s)]
    cmd += ["-i", str(path), "-ac", "1", "-ar", str(SAMPLE_RATE), "-f", "s16le", "-"]
    raw = subprocess.run(cmd, check=True, capture_output=True).stdout
    return np.frombuffer(raw, dtype=np.int16).astype(np.float32) / 32768.0


class FileSource:
    """Frames from an audio file. ``realtime=True`` paces delivery like a live input."""

    def __init__(self, path: str | Path, realtime: bool = False, start_s: float = 0.0) -> None:
        self.path = Path(path)
        self.realtime = realtime
        self.start_s = start_s

    def frames(self) -> Iterator[Frame]:
        samples = load_audio(self.path, self.start_s)
        t0 = time.perf_counter()
        for fr in ArraySource(samples).frames():
            if self.realtime:
                lag = fr.t_end - (time.perf_counter() - t0)
                if lag > 0:
                    time.sleep(lag)
            yield fr


def list_devices() -> list[dict]:
    """Input devices PortAudio can see (needs the optional ``sounddevice`` package)."""
    import sounddevice as sd

    out = []
    for i, d in enumerate(sd.query_devices()):
        if d["max_input_channels"] > 0:
            host = sd.query_hostapis(d["hostapi"])["name"]
            out.append({"index": i, "name": d["name"], "channels": d["max_input_channels"], "rate": int(d["default_samplerate"]), "host": host})
    return out


class DeviceSource:
    """Live input from a sound card / USB mixer.

    ``device``: index or part of the name (e.g. "X32", "Focusrite"); ``channel``: 0-based
    channel to use on a multi-channel interface (default: average of all channels).
    """

    def __init__(self, device: int | str | None = None, channel: int | None = None, samplerate: int | None = None, block_s: float = 0.02, host: str | None = None) -> None:
        """``host``: prefer this Windows driver type when a name matches several ("WASAPI", "MME", "WDM-KS")."""
        import sounddevice as sd

        self._sd = sd
        if isinstance(device, str) and device.isdigit():
            device = int(device)
        if isinstance(device, str):
            matches = [d for d in list_devices() if device.lower() in d["name"].lower()]
            if host:
                matches = [d for d in matches if host.lower() in d["host"].lower()] or matches
            if not matches:
                raise ValueError(f"no input device matching {device!r} (see: python -m projector.asr devices)")
            device = matches[0]["index"]
        info = sd.query_devices(device, "input")
        self.device = device
        self.channel = channel
        self.samplerate = int(samplerate or info["default_samplerate"])
        self.channels = int(info["max_input_channels"]) if channel is not None else min(2, int(info["max_input_channels"]))
        if channel is not None and channel >= self.channels:
            raise ValueError(f"device has {self.channels} channels; channel {channel} doesn't exist")
        self.block = int(self.samplerate * block_s)
        self._q: queue.Queue[np.ndarray] = queue.Queue(maxsize=500)
        self.overruns = 0

    def _callback(self, indata, frames, time_info, status) -> None:  # PortAudio thread
        if status:
            self.overruns += 1
        x = indata[:, self.channel] if self.channel is not None else indata.mean(axis=1)
        try:
            self._q.put_nowait(x.copy())
        except queue.Full:
            self.overruns += 1

    def frames(self) -> Iterator[Frame]:
        framer = _Framer()
        with self._sd.InputStream(device=self.device, channels=self.channels, samplerate=self.samplerate, blocksize=self.block, dtype="float32", callback=self._callback):
            while True:
                yield from framer.push(resample(self._q.get(), self.samplerate))


class WavRecorder:
    """Writes 16 kHz mono 16-bit WAV as frames pass through (service recordings for the test corpus)."""

    def __init__(self, path: str | Path) -> None:
        import wave

        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._w = wave.open(str(self.path), "wb")
        self._w.setnchannels(1)
        self._w.setsampwidth(2)
        self._w.setframerate(SAMPLE_RATE)
        self.seconds = 0.0

    def write(self, samples: np.ndarray) -> None:
        self._w.writeframes((np.clip(samples, -1, 1) * 32767).astype("<i2").tobytes())
        self.seconds += len(samples) / SAMPLE_RATE

    def close(self) -> None:
        self._w.close()

    def tee_open(self, frames: Iterator[Frame]) -> Iterator[Frame]:
        """Like ``tee`` but keeps the file open (a live input that may be reopened)."""
        for f in frames:
            self.write(f.samples)
            yield f

    def tee(self, frames: Iterator[Frame]) -> Iterator[Frame]:
        try:
            for f in frames:
                self.write(f.samples)
                yield f
        finally:
            self.close()
