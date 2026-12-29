"""Run the whole thing: listen, detect, project.

    python -m projector live --device "X32" --channel 0          # from the mixer
    python -m projector live --file sermon.wav                   # replay a recording at real speed
    options: --model base.en | --engine deepgram | --no-auto | --translation KJV | --port 8765

Open http://127.0.0.1:8765/display on the screen (or in OBS). Confident verse calls appear
by themselves; the rest are queued (GET /api/queue) for the operator console (Phase 5).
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
    args = ap.parse_args(argv)
    return asyncio.run(_live(args))


async def _live(args) -> int:
    from projector.asr.factory import make_recognizer
    from projector.audio import DeviceSource, FileSource
    from projector.bible.store import BibleStore
    from projector.display.hub import DisplayHub
    from projector.display.server import make_app
    from projector.live import Engine

    bible = BibleStore.load_default()
    hub = DisplayHub()
    app = make_app(hub=hub, bible=bible, token=args.token)
    engine = Engine(hub, bible, make_recognizer(args.engine, args.model), asyncio.get_running_loop(), auto=not args.no_auto, default_translation=args.translation)

    async def api_queue(request):
        return web.json_response([{"ref": q.event.ref, "display": q.display, "confidence": q.event.confidence, "translation": q.event.translation} for q in engine.queue])

    async def api_transcript(request):
        return web.json_response(list(engine.transcript)[-30:])

    app.router.add_get("/api/queue", api_queue)
    app.router.add_get("/api/transcript", api_transcript)
    runner = web.AppRunner(app)
    await runner.setup()
    await web.TCPSite(runner, args.host, args.port).start()
    print(f"display: http://{args.host}:{args.port}/display", flush=True)
    source = FileSource(args.file, realtime=True) if args.file else DeviceSource(args.device, channel=args.channel)
    engine.start(source.frames())
    try:
        while engine._thread and engine._thread.is_alive():
            await asyncio.sleep(0.5)
        if args.file:
            await asyncio.sleep(2)  # let the last slide reach the displays
            print(json.dumps({"latency": hub.recorder.summary(kind="verse"), "queued": [q.display for q in engine.queue]}, indent=2))
    except (KeyboardInterrupt, asyncio.CancelledError):
        engine.stop()
    finally:
        await runner.cleanup()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
