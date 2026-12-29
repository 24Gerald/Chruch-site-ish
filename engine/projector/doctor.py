"""Pre-service health check.

    python -m projector doctor                       # software, Bibles, models, speed, port
    python -m projector doctor --mic "X32" --channel 0   # plus a 10-second test of the input

Prints one line per check: [ok], [warn] (works, but look at it) or [FAIL] (fix before the
service). Exit code 1 if anything failed. Plain ASCII so it reads right in any Windows console.
"""

from __future__ import annotations

import importlib.util
import platform
import socket
import sys
import time

import numpy as np

RESULTS: list[tuple[str, str, str]] = []


def _say(level: str, what: str, detail: str = "") -> None:
    RESULTS.append((level, what, detail))
    tag = {"ok": "[ok]  ", "warn": "[warn]", "fail": "[FAIL]"}[level]
    print(f"{tag} {what}" + (f"\n         {detail}" if detail else ""), flush=True)


def check_python() -> None:
    v = sys.version_info
    if v >= (3, 11):
        _say("ok", f"Python {platform.python_version()} on {platform.system()} {platform.release()}")
    else:
        _say("fail", f"Python {platform.python_version()} is too old", "install Python 3.11 or newer (python.org or: winget install Python.Python.3.12)")


def check_packages() -> None:
    need = {"numpy": "core", "aiohttp": "server", "faster_whisper": "asr", "onnxruntime": "asr", "sounddevice": "audio"}
    nice = {"scipy": "better resampling", "websockets": "cloud recognition (Deepgram)"}
    missing = [f"{m} ({g})" for m, g in need.items() if importlib.util.find_spec(m) is None]
    if missing:
        _say("fail", "missing packages: " + ", ".join(missing), 'in the engine folder run: python -m pip install -e ".[asr,audio,server]"')
    else:
        _say("ok", "required packages installed")
    opt = [f"{m} - {why}" for m, why in nice.items() if importlib.util.find_spec(m) is None]
    if opt:
        _say("warn", "optional packages not installed", "; ".join(opt))


def check_bibles() -> None:
    from projector.bible.store import BibleStore

    store = BibleStore.load_default()
    if not store.translations:
        _say("fail", "no Bible translations installed", "run: python -m projector.bible fetch")
        return
    _say("ok", f"Bibles: {', '.join(store.translations)} (default {store.default})")
    p = store.get("JHN.3.16", store.default)
    if not p.found:
        _say("fail", "John 3:16 not found in the default translation: the pack may be damaged", "run: python -m projector.bible fetch --refresh")


def check_models() -> list[str]:
    from projector.asr.whisper import MODELS_DIR, local_model

    have = [m for m in ("tiny.en", "base.en", "small.en", "medium.en", "large-v3-turbo", "distil-small.en") if local_model(m)]
    if have:
        _say("ok", f"speech models saved for offline use: {', '.join(have)}")
    else:
        _say("warn", "no speech models saved locally: the first start needs internet", f"run: python -m projector.asr download base.en small.en   (saved in {MODELS_DIR})")
    return have


def check_suggestions() -> None:
    try:
        from projector.suggest.vectors import VerseVectors
    except ImportError:
        return
    if importlib.util.find_spec("fastembed") is None:
        _say("warn", "scripture suggestions use word overlap only (fastembed not installed)", 'for meaning search: python -m pip install fastembed, then python -m projector.suggest build')
    elif VerseVectors.load() is None:
        _say("warn", "scripture suggestions: meaning index not built yet (word overlap only)", "run once: python -m projector.suggest build   (a few minutes)")
    else:
        _say("ok", "scripture suggestions: meaning index ready")


def check_gpu() -> bool:
    try:
        import ctranslate2

        n = ctranslate2.get_cuda_device_count()
    except Exception:
        n = 0
    if n:
        _say("ok", f"NVIDIA GPU available ({n}): larger, more accurate models will run fast", "try --model small.en or large-v3-turbo")
    else:
        _say("ok", "no NVIDIA GPU: running on the CPU (fine for base.en / small.en on most PCs)")
    return bool(n)


def check_ffmpeg() -> None:
    import shutil

    if shutil.which("ffmpeg"):
        _say("ok", "ffmpeg found (needed only to replay mp3 / m4a recordings)")
    else:
        _say("warn", "ffmpeg not found: live input and .wav recordings work; mp3 / m4a recordings need it", "install: winget install Gyan.FFmpeg")


def check_port(port: int) -> None:
    s = socket.socket()
    try:
        s.bind(("127.0.0.1", port))
        _say("ok", f"port {port} is free")
    except OSError:
        _say("fail", f"port {port} is in use", "is the engine already running? close it, or start with --port 8766")
    finally:
        s.close()


def check_speed(models: list[str], gpu: bool) -> str:
    """Time one recognition pass. The streamer re-reads every max(0.5 s, 1.2 x pass)."""
    try:
        from projector.asr.biasing import bias_prompt
        from projector.asr.whisper import FasterWhisperBackend
    except ImportError:
        return "base.en"
    import wave
    from pathlib import Path

    sample = Path(__file__).resolve().parents[2] / "data" / "samples" / "speech-check.wav"
    with wave.open(str(sample)) as w:
        audio = np.frombuffer(w.readframes(w.getnframes()), dtype="<i2").astype(np.float32) / 32768.0
    choice = "base.en"
    for m in [x for x in ("tiny.en", "base.en", "small.en") if x in models] or ["base.en"]:
        try:
            be = FasterWhisperBackend(m, device="auto" if gpu else "cpu")
            be.transcribe(audio, prompt=bias_prompt())
            t0 = time.perf_counter()
            for _ in range(2):
                words = be.transcribe(audio, prompt=bias_prompt())
            dt = (time.perf_counter() - t0) / 2
            heard = "".join(w.text for w in words).strip()
        except Exception as exc:
            _say("warn", f"couldn't time {m}: {exc.__class__.__name__}")
            continue
        delay = max(0.5, 1.2 * dt) + dt
        understood = "john" in heard.lower() and ("16" in heard or "sixteen" in heard.lower())
        level = "ok" if delay < 1.5 and understood else "warn"
        _say(level, f"{m}: one pass {dt * 1000:.0f} ms -> text about {delay:.1f} s after the words", f"heard: {heard[:90]}" + ("" if understood else "   (didn't catch 'John ... 16')"))
        if delay < 1.5 and understood:
            choice = m
    _say("ok", f"suggested model for this PC: {choice}", f"start with: python -m projector live --device ... --model {choice}")
    return choice


def check_devices(mic: str | None, channel: int | None, seconds: float = 10.0, host: str | None = None) -> None:
    try:
        from projector.audio import DeviceSource, list_devices
    except ImportError:
        return
    try:
        devs = list_devices()
    except Exception as exc:
        _say("fail", f"can't list audio inputs: {exc}", 'install with: python -m pip install sounddevice')
        return
    if not devs:
        _say("fail", "no audio inputs found", "plug in the USB audio interface / mixer and check Windows sound settings")
        return
    _say("ok", f"{len(devs)} audio input(s) found", "\n         ".join(f"{d['index']:>3}  {d['name']}  ({d['channels']} ch, {d['host']})" for d in devs))
    if mic is None:
        return
    from projector.vad import SpeechGate, default_vad

    try:
        src = DeviceSource(mic, channel=channel, host=host)
    except Exception as exc:
        _say("fail", f"can't open input {mic!r}: {exc}")
        return
    print(f"         listening to {mic!r} for {seconds:.0f} s - speak into the pastor's mic now ...", flush=True)
    gate = SpeechGate(default_vad())
    levels, speech_levels, peak = [], [], 0.0
    t_end = time.time() + seconds
    for f in src.frames():
        g = gate.push(f)
        rms = float(np.sqrt(np.mean(f.samples.astype(np.float64) ** 2)))
        db = 20 * np.log10(max(rms, 1e-10))
        levels.append(db)
        if g.speaking:
            speech_levels.append(db)
        peak = max(peak, float(np.max(np.abs(f.samples))))
        if time.time() > t_end:
            break
    peak_db = 20 * np.log10(max(peak, 1e-10))
    if not speech_levels:
        _say("fail", "no speech heard on this input", "check the cable / aux send, the channel number, and that the mic is on in the mixer")
        return
    avg = float(np.mean(speech_levels))
    detail = f"speech level about {avg:.0f} dBFS, peak {peak_db:.0f} dBFS, background {np.percentile(levels, 10):.0f} dBFS"
    if peak_db > -1:
        _say("warn", "input is clipping (too loud)", detail + "\n         turn the aux send / interface gain down until peaks stay below -6 dBFS")
    elif avg < -45:
        _say("warn", "input is very quiet", detail + "\n         turn the aux send / interface gain up (aim for speech around -25 dBFS)")
    else:
        _say("ok", "input level is good", detail)
    if src.overruns:
        _say("warn", f"{src.overruns} audio buffer overruns", "the PC was too busy; close other programs")


def run(args) -> int:
    print("Projection engine health check\n")
    check_python()
    check_packages()
    check_bibles()
    models = check_models()
    check_suggestions()
    gpu = check_gpu()
    check_ffmpeg()
    check_port(args.port)
    if not args.quick:
        check_speed(models, gpu)
    check_devices(args.mic, args.channel, args.seconds, getattr(args, "host_api", None))
    fails = sum(1 for r in RESULTS if r[0] == "fail")
    warns = sum(1 for r in RESULTS if r[0] == "warn")
    print(f"\n{'READY' if not fails else 'NOT READY'}: {fails} problem(s), {warns} warning(s)")
    return 1 if fails else 0
