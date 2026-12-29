"""Speech recognition CLI.

    python -m projector.asr devices
    python -m projector.asr transcribe sermon.wav [--model small.en] [--engine deepgram] [--partials]
    python -m projector.asr live --device "X32" --channel 0 [--model base.en]
    python -m projector.asr bench clip.wav --models tiny.en,base.en,small.en [--ref transcript.txt]
    python -m projector.asr download base.en small.en     # keep models in data/models for offline use
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from projector.asr.biasing import BookNameCorrector
from projector.asr.factory import make_recognizer
from projector.asr.wer import wer
from projector.audio import DeviceSource, FileSource, list_devices
from projector.pipeline import Pipeline


def _print_update(u, partials: bool) -> None:
    if u.kind == "final" and u.words:
        lat = u.emitted_at - u.t1
        fixed = u.meta.get("corrected_text")
        print(f"[{u.t0:7.2f}-{u.t1:7.2f} +{lat:4.2f}s] {fixed or u.text}" + (f"   (heard: {u.text})" if fixed else ""), flush=True)
    elif partials and u.words:
        print(f"    ... {u.text}", flush=True)


def cmd_devices(args) -> int:
    try:
        for d in list_devices():
            print(f"{d['index']:>3}  {d['name']}  ({d['channels']} ch, {d['rate']} Hz, {d['host']})")
    except (ImportError, OSError) as exc:
        print(f"can't list devices ({exc}); install with: pip install sounddevice", file=sys.stderr)
        return 1
    return 0


def _pipeline(args, simulate: bool) -> Pipeline:
    rec = make_recognizer(args.engine, args.model, bias=not args.no_bias, extra_terms=args.term)
    return Pipeline(rec, corrector=BookNameCorrector(), simulate=simulate)


def cmd_transcribe(args) -> int:
    pipe = _pipeline(args, simulate=not args.realtime)
    for u in pipe.run(FileSource(args.file, realtime=args.realtime).frames()):
        _print_update(u, args.partials)
    s = pipe.stats
    print(json.dumps({"audio_s": round(s.audio_s, 1), "realtime_factor": round(s.realtime_factor, 3), "latency": pipe.latency_summary()}, indent=2))
    return 0


def cmd_live(args) -> int:
    pipe = _pipeline(args, simulate=False)
    src = DeviceSource(args.device, channel=args.channel)
    print(f"listening on device {src.device}, channel {args.channel if args.channel is not None else 'mix'} - Ctrl+C to stop")
    try:
        for u in pipe.run(src.frames()):
            _print_update(u, args.partials)
    except KeyboardInterrupt:
        pass
    print(json.dumps(pipe.latency_summary(), indent=2))
    return 0


def cmd_bench(args) -> int:
    ref = Path(args.ref).read_text(encoding="utf-8") if args.ref else None
    rows = []
    for model in args.models.split(","):
        args.model = model
        pipe = _pipeline(args, simulate=True)
        for _ in pipe.run(FileSource(args.file).frames()):
            pass
        lat = pipe.recorder.summary(kind="asr")["stages_ms"]
        row = {
            "model": model,
            "rtf": round(pipe.stats.realtime_factor, 3),
            "final_p50_ms": lat.get("asr_final", {}).get("p50"),
            "final_p90_ms": lat.get("asr_final", {}).get("p90"),
            "partial_p50_ms": lat.get("asr_partial", {}).get("p50"),
        }
        if ref is not None:
            row["wer"] = round(wer(ref, pipe.stats.text)[0], 3)
        rows.append(row)
        print(json.dumps(row), flush=True)
    return 0


def cmd_download(args) -> int:
    from projector.asr.whisper import download

    for name in args.models:
        print(f"downloading {name} ...", flush=True)
        print(f"  saved in {download(name)}")
    return 0


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="python -m projector.asr")
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("devices").set_defaults(fn=cmd_devices)
    p = sub.add_parser("download", help="save Whisper models in data/models for offline use")
    p.add_argument("models", nargs="+")
    p.set_defaults(fn=cmd_download)

    def common(p):
        p.add_argument("--engine", default="whisper", choices=["whisper", "deepgram"])
        p.add_argument("--model", default="base.en")
        p.add_argument("--no-bias", action="store_true", help="don't steer the recogniser towards Bible names")
        p.add_argument("--term", action="append", help="extra word to recognise (pastor's name, church name...)")
        p.add_argument("--partials", action="store_true")

    p = sub.add_parser("transcribe")
    p.add_argument("file")
    p.add_argument("--realtime", action="store_true", help="feed the file at real speed, like a live input")
    common(p)
    p.set_defaults(fn=cmd_transcribe)
    p = sub.add_parser("live")
    p.add_argument("--device", help="index or part of the device name")
    p.add_argument("--channel", type=int, help="0-based input channel on a multi-channel interface")
    common(p)
    p.set_defaults(fn=cmd_live)
    p = sub.add_parser("bench")
    p.add_argument("file")
    p.add_argument("--models", default="tiny.en,base.en,small.en")
    p.add_argument("--ref", help="text file with the correct transcript, for WER")
    common(p)
    p.set_defaults(fn=cmd_bench)
    args = ap.parse_args(argv)
    return args.fn(args)


if __name__ == "__main__":
    raise SystemExit(main())
