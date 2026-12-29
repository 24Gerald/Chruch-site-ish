"""Console routes, added to the display server's app.

    GET  /console                    the operator console
    WS   /ws/console                 state + commands
    POST /api/command  {"cmd": ...}  same commands over HTTP (scripts, Stream Deck, ...)
    GET  /api/queue | /api/transcript | /api/log | /api/log.csv
"""

from __future__ import annotations

import json
from dataclasses import asdict
from pathlib import Path

from aiohttp import WSMsgType, web

from projector.console.hub import CommandError, ConsoleHub

CONSOLE_DIR = Path(__file__).resolve().parents[3] / "console"
CONSOLE = web.AppKey("console", ConsoleHub)
CONSOLE_TOKEN = web.AppKey("console_token", str)


def _json(data, status: int = 200) -> web.Response:
    return web.json_response(data, status=status, dumps=lambda o: json.dumps(o, ensure_ascii=False))


async def console_page(request):
    return web.FileResponse(CONSOLE_DIR / "index.html", headers={"Cache-Control": "no-cache"})


async def console_ws(request):
    hub = request.app[CONSOLE]
    token = request.app[CONSOLE_TOKEN]
    ws = web.WebSocketResponse(heartbeat=10)
    await ws.prepare(request)
    if token and request.query.get("token") != token:
        await ws.send_json({"type": "error", "error": "bad or missing token"})
        await ws.close()
        return ws
    hub.clients.add(ws)
    await ws.send_str(json.dumps(hub.init_message(), ensure_ascii=False))
    try:
        async for msg in ws:
            if msg.type != WSMsgType.TEXT:
                continue
            data = json.loads(msg.data)
            reply = {"type": "result", "req": data.get("req"), "cmd": data.get("cmd")}
            try:
                reply.update(ok=True, data=await hub.command(data))
            except (CommandError, KeyError, ValueError) as exc:
                reply.update(ok=False, error=str(exc))
            await ws.send_str(json.dumps(reply, ensure_ascii=False))
    finally:
        hub.clients.discard(ws)
    return ws


async def api_command(request):
    try:
        data = await hub_call(request)
    except (CommandError, KeyError, ValueError) as exc:
        return _json({"ok": False, "error": str(exc)}, 400)
    return _json({"ok": True, "data": data})


async def hub_call(request):
    return await request.app[CONSOLE].command(await request.json())


async def api_queue(request):
    return _json([asdict(q) for q in request.app[CONSOLE].queue])


async def api_transcript(request):
    return _json(list(request.app[CONSOLE].transcript)[-50:])


async def api_log(request):
    return _json(request.app[CONSOLE].log)


STARTED = __import__("time").time()


async def api_health(request):
    import time

    from projector import __version__

    hub = request.app[CONSOLE]
    displays = hub.display.status()["displays"]
    return _json({
        "version": __version__,
        "uptime_s": round(time.time() - STARTED),
        "engine": hub.engine_status,
        "screens": sum(1 for d in displays if not d.get("preview") and not str(d.get("name", "")).startswith("console")),
        "consoles": len(hub.clients),
        "live": hub.display.live.title if hub.display.live else None,
    })


async def api_log_csv(request):
    return web.Response(text=request.app[CONSOLE].log_csv(), content_type="text/csv", headers={"Content-Disposition": "attachment; filename=service-log.csv"})


def add_console(app: web.Application, hub: ConsoleHub, token: str = "") -> None:
    app[CONSOLE] = hub
    app[CONSOLE_TOKEN] = token
    app.add_routes(
        [
            web.get("/console", console_page),
            web.get("/ws/console", console_ws),
            web.post("/api/command", api_command),
            web.get("/api/queue", api_queue),
            web.get("/api/transcript", api_transcript),
            web.get("/api/log", api_log),
            web.get("/api/log.csv", api_log_csv),
            web.get("/api/health", api_health),
            web.static("/console/static", CONSOLE_DIR, show_index=False),
        ]
    )
