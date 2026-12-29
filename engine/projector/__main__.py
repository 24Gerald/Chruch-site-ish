"""Run the whole thing: listen, detect, project.

    python -m projector live --device "X32" --channel 0          # from the mixer
    python -m projector live --file sermon.wav                   # replay a recording at real speed
    options: --model base.en | --engine deepgram | --no-auto | --translation KJV | --port 8765

Open http://127.0.0.1:8765/display on the screen (or in OBS). Confident verse calls appear
by themselves; the rest wait in the operator console's queue: http://127.0.0.1:8765/console

    python -m projector serve                                    # console + display, no listening
"""

from __future__ import annotations

import argparse
import asyncio
import json

from aiohttp import web


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="python -m projector")
    sub = ap.add_subparsers(dest="cmd", required=True)
    lv = sub.add_parser("live")
    src = lv.add_mutually_exclusive_group(required=True)
    src.add_argument("--device", help="input device index or part of its name")
    src.add_argument("--file", help="audio file, replayed at real speed")
    lv.add_argument("--channel", type=int)
    lv.add_argument("--engine", default="whisper", choices=["whisper", "deepgram"])
    lv.add_argument("--model", default="base.en")
    lv.add_argument("--no-auto", action="store_true", help="never put anything on screen by itself; queue everything")
    lv.add_argument("--translation", help="default translation (else the first installed, KJV if present)")
    lv.add_argument("--host", default="127.0.0.1")
    lv.add_argument("--port", type=int, default=8765)
    lv.add_argument("--token", default="")
    lv.add_argument("--stay", action="store_true", help="with --file: keep the console open after the recording ends")
    sv = sub.add_parser("serve", help="console + display without listening (run slides by hand)")
    sv.add_argument("--host", default="127.0.0.1")
    sv.add_argument("--port", type=int, default=8765)
    sv.add_argument("--token", default="")
    args = ap.parse_args(argv)
    return asyncio.run(_live(args))


async def _live(args) -> int:
    from projector.asr.factory import make_recognizer
    from projector.audio import DeviceSource, FileSource
    from projector.bible.store import BibleStore
    from projector.console.hub import ConsoleHub
    from projector.display.hub import DisplayHub
    from projector.display.server import make_app
    from projector.live import Engine

    bible = BibleStore.load_default()
    hub = DisplayHub()
    console = ConsoleHub(hub, bible)
    if getattr(args, "translation", None):
        console.settings.translation = args.translation.upper()
    if getattr(args, "no_auto", False):
        console.settings.auto = False
    app = make_app(hub=hub, bible=bible, token=args.token, console=console)
    runner = web.AppRunner(app)
    await runner.setup()
    await web.TCPSite(runner, args.host, args.port).start()
    print(f"console: http://{args.host}:{args.port}/console", flush=True)
    print(f"display: http://{args.host}:{args.port}/display   (lower third: /display?layout=lower-third)", flush=True)
    try:
        if args.cmd == "serve":
            while True:
                await asyncio.sleep(3600)
        engine = Engine(console, make_recognizer(args.engine, args.model), asyncio.get_running_loop())
        source = FileSource(args.file, realtime=True) if args.file else DeviceSource(args.device, channel=args.channel)
        engine.start(source.frames())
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
        await runner.cleanup()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
