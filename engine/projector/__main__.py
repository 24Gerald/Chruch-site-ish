"""Run the whole thing: listen, detect, project.

    python -m projector live --device "X32" --channel 0          # from the mixer
    python -m projector live --file sermon.wav                   # replay a recording at real speed
    options: --model base.en | --engine deepgram | --no-auto | --translation KJV | --port 8765

Open http://127.0.0.1:8765/display on the screen (or in OBS). Confident verse calls appear
by themselves; the rest wait in the operator console's queue: http://127.0.0.1:8765/console

    python -m projector serve                                    # console + display, no listening
    python -m projector doctor [--mic "X32" --channel 0]         # pre-service health check
    python -m projector report [data/logs/service-....jsonl]     # after-service report
    python -m projector supervise live --device "X32"            # restart by itself after a crash
    python -m projector update [--check | --rollback]            # between services only
    add --record --consent "who agreed" to live to keep the audio for the test corpus
"""

from __future__ import annotations

import argparse
import asyncio
import json
from pathlib import Path

from aiohttp import web


REPO = Path(__file__).resolve().parents[2]


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="python -m projector")
    sub = ap.add_subparsers(dest="cmd", required=True)
    lv = sub.add_parser("live")
    src = lv.add_mutually_exclusive_group()
    src.add_argument("--device", help="input device index or part of its name (default: the Windows default input)")
    src.add_argument("--file", help="audio file, replayed at real speed")
    lv.add_argument("--channel", type=int, help="0-based input channel on a multi-channel interface")
    lv.add_argument("--host-api", help="Windows driver type to prefer for --device: WASAPI, MME, WDM-KS")
    lv.add_argument("--record", action="store_true", help="save the audio, transcript and detections in data/recordings/ (needs --consent)")
    lv.add_argument("--consent", default="", help="who agreed to being recorded, e.g. 'Pastor A, Pastor B, 2027-01-10'")
    lv.add_argument("--engine", default="whisper", choices=["whisper", "deepgram"])
    lv.add_argument("--model", default="base.en")
    lv.add_argument("--no-auto", action="store_true", help="never put anything on screen by itself; queue everything")
    lv.add_argument("--translation", help="default translation (else the first installed, KJV if present)")
    lv.add_argument("--host", default="127.0.0.1")
    lv.add_argument("--port", type=int, default=8765)
    lv.add_argument("--token", default="")
    lv.add_argument("--stay", action="store_true", help="with --file: keep the console open after the recording ends")
    lv.add_argument("--ccli-licence", default="", help="the church's CCLI licence number (shown on CCLI song slides)")
    dc = sub.add_parser("doctor", help="check this PC before a service")
    dc.add_argument("--mic", help="also test this input for 10 s (index or part of the name)")
    dc.add_argument("--channel", type=int)
    dc.add_argument("--host-api", help="Windows driver type to prefer: WASAPI, MME, WDM-KS")
    dc.add_argument("--seconds", type=float, default=10.0)
    dc.add_argument("--port", type=int, default=8765)
    dc.add_argument("--quick", action="store_true", help="skip the speed test")
    rp = sub.add_parser("report", help="after-service report from the service log")
    rp.add_argument("logs", nargs="*")
    rp.add_argument("--ccli-csv", help="also write song usage (title, CCLI number, times shown) to this CSV, for CCLI reporting")
    up = sub.add_parser("update", help="install the newest version (never during a service)")
    up.add_argument("--check", action="store_true", help="only say whether there is a newer version")
    up.add_argument("--rollback", action="store_true", help="go back to the version before the last update")
    up.add_argument("--port", type=int, default=8765)
    sub.add_parser("supervise", help="run 'live ...' or 'serve ...' and restart it if it crashes", add_help=False)
    sv = sub.add_parser("serve", help="console + display without listening (run slides by hand)")
    sv.add_argument("--host", default="127.0.0.1")
    sv.add_argument("--port", type=int, default=8765)
    sv.add_argument("--token", default="")
    sv.add_argument("--ccli-licence", default="", help="the church's CCLI licence number (shown on CCLI song slides)")
    if argv is None:
        import sys

        argv = sys.argv[1:]
    if argv and argv[0] == "supervise":
        from projector.runtime import supervise

        return supervise(argv[1:] or ["live"])
    args = ap.parse_args(argv)
    if args.cmd == "doctor":
        from projector.doctor import run

        return run(args)
    if args.cmd == "report":
        from projector.report import run

        return run(args.logs, args.ccli_csv)
    if args.cmd == "update":
        from projector.update import main as update

        return update(check=args.check, roll_back=args.rollback, port=args.port)
    if args.cmd == "live" and args.record and not args.consent.strip():
        ap.error("--record needs --consent: say who agreed to being recorded (recordings are only used to test the engine)")
    from projector.runtime import KeepAwake, setup_logging

    print(f"log: {setup_logging()}", flush=True)
    with KeepAwake():
        return asyncio.run(_live(args))


async def _live(args) -> int:
    from projector.asr.factory import make_recognizer
    from projector.audio import DeviceSource, FileSource
    from projector.bible.store import BibleStore
    from projector.console.hub import ConsoleHub
    from projector.display.hub import DisplayHub
    from projector.display.server import make_app
    from projector.live import Engine

    from projector import state

    bible = BibleStore.load_default()
    hub = DisplayHub()
    console = ConsoleHub(hub, bible, state_path=state.STATE_PATH)
    print(state.restore(console), flush=True)
    if getattr(args, "translation", None):
        console.settings.translation = args.translation.upper()
    if getattr(args, "no_auto", False):
        console.settings.auto = False
    console.settings.ccli_licence = getattr(args, "ccli_licence", "") or ""
    app = make_app(hub=hub, bible=bible, token=args.token, console=console)
    runner = web.AppRunner(app)
    await runner.setup()
    await web.TCPSite(runner, args.host, args.port).start()
    print(f"console: http://{args.host}:{args.port}/console", flush=True)
    print(f"display: http://{args.host}:{args.port}/display   (lower third: /display?layout=lower-third)", flush=True)
    rec = None
    try:
        if args.cmd == "serve":
            while True:
                await asyncio.sleep(3600)
        record_dir = None
        if args.file:
            frames = FileSource(args.file, realtime=True).frames()
        else:  # a function, so the engine can reopen the input if it's unplugged
            frames = lambda: DeviceSource(args.device, channel=args.channel, host=args.host_api).frames()  # noqa: E731
        if args.record:
            from datetime import datetime

            from projector.audio import WavRecorder

            record_dir = REPO / "data" / "recordings" / datetime.now().strftime("%Y-%m-%d_%H%M")
            record_dir.mkdir(parents=True, exist_ok=True)
            (record_dir / "session.json").write_text(json.dumps({"consent": args.consent, "started": datetime.now().isoformat(timespec="seconds"), "device": args.device or args.file, "channel": args.channel, "model": args.model, "engine": args.engine}, indent=2), encoding="utf-8")
            rec = WavRecorder(record_dir / "audio.wav")
            if callable(frames):
                opener = frames
                frames = lambda: rec.tee_open(opener())  # noqa: E731
            else:
                frames = rec.tee(frames)
            print(f"recording to {record_dir}", flush=True)
        from projector.bench.systems import make_suggester

        suggester = make_suggester()
        print(f"scripture suggestions: {'meaning + word overlap' if suggester.vectors is not None else 'word overlap only (build the meaning index: python -m projector.suggest build)'}", flush=True)
        engine = Engine(console, make_recognizer(args.engine, args.model), asyncio.get_running_loop(), record_dir=record_dir, suggester=suggester)
        engine.start(frames)
        while engine.running:
            await asyncio.sleep(0.5)
        if args.file:
            await asyncio.sleep(2)  # let the last slide reach the displays
            print(json.dumps({"latency": hub.recorder.summary(kind="verse"), "queued": [q.display for q in console.queue]}, indent=2))
            if getattr(args, "stay", False):
                while True:
                    await asyncio.sleep(3600)
    except (KeyboardInterrupt, asyncio.CancelledError):
        pass
    finally:
        if rec is not None:
            rec.close()
        await runner.cleanup()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
