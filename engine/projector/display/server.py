"""Local web server: the display page, its WebSocket, and a small control API.

    GET  /display?layout=fullscreen|lower-third&theme=NAME&name=Main   the page for OBS / a monitor
    WS   /ws/display                                                   display pages connect here
    GET  /api/state                     what's live, connected displays, history
    POST /api/show      {"ref": "JHN.3.16-18", "translation": "KJV"}
    POST /api/show_text {"title": "Announcements", "text": "..."}
    POST /api/clear | /api/undo
    POST /api/blackout  {"on": true}
    POST /api/page      {"page": "next" | "prev" | 2}
    POST /api/theme     {"layout": "fullscreen", "theme": "modern"}
    GET  /api/themes | /api/latency | /api/obs

By default it listens on 127.0.0.1 (this PC only). To drive a screen from another PC on
the church network, start it with ``--host 0.0.0.0 --token SECRET``: display pages stay
open (they only receive), control calls must then send ``X-Token: SECRET``.
"""

from __future__ import annotations

import json
from pathlib import Path

from aiohttp import WSMsgType, web

from projector.bible.store import BibleStore, TranslationUnavailable
from projector.display.hub import DisplayHub
from projector.display.obs import ObsAutomation, ObsClient
from projector.display.slides import passage_slide, text_slide

DISPLAY_DIR = Path(__file__).resolve().parents[3] / "display"

HUB = web.AppKey("hub", DisplayHub)
BIBLE = web.AppKey("bible", BibleStore)
TOKEN = web.AppKey("token", str)
OBS = web.AppKey("obs", object)


def _json(data, status: int = 200) -> web.Response:
    return web.json_response(data, status=status, dumps=lambda o: json.dumps(o, ensure_ascii=False))


@web.middleware
async def auth(request: web.Request, handler):
    token = request.app[TOKEN]
    if token and request.path.startswith("/api/") and request.method != "GET":
        if request.headers.get("X-Token") != token and request.query.get("token") != token:
            return _json({"error": "bad or missing token"}, 401)
    return await handler(request)


async def display_ws(request: web.Request) -> web.WebSocketResponse:
    hub = request.app[HUB]
    ws = web.WebSocketResponse(heartbeat=10, max_msg_size=1 << 16)
    await ws.prepare(request)
    client = None
    try:
        async for msg in ws:
            if msg.type != WSMsgType.TEXT:
                continue
            data = json.loads(msg.data)
            if data.get("type") == "hello" and client is None:
                client = await hub.add_client(ws, data)
            elif client is not None:
                hub.on_client_message(client, data)
    finally:
        if client is not None:
            hub.remove_client(client)
    return ws


async def root(request: web.Request) -> web.Response:
    from projector.console.server import CONSOLE

    raise web.HTTPFound("/console" if CONSOLE in request.app else "/display")


async def page(request: web.Request) -> web.FileResponse:
    return web.FileResponse(DISPLAY_DIR / "index.html", headers={"Cache-Control": "no-cache"})


async def api_state(request):
    return _json(request.app[HUB].status())


async def api_show(request):
    body = await request.json()
    bible = request.app[BIBLE]
    requested = body.get("translation")
    code, _ = bible.resolve(requested)
    try:
        passage = bible.get(body["ref"], code)
    except (ValueError, KeyError, TranslationUnavailable) as exc:
        return _json({"error": str(exc)}, 400)
    if not passage.found:
        return _json({"error": f"{body['ref']} not found in {code}", "missing": passage.missing}, 404)
    slide = passage_slide(passage, bible.meta(code), requested)
    await request.app[HUB].show(slide)
    return _json({"ok": True, "slide": slide.to_dict()})


async def api_show_text(request):
    body = await request.json()
    slide = text_slide(body.get("title", ""), body.get("text", ""))
    await request.app[HUB].show(slide)
    return _json({"ok": True, "slide": slide.to_dict()})


async def api_clear(request):
    await request.app[HUB].clear()
    return _json({"ok": True})


async def api_undo(request):
    s = await request.app[HUB].undo()
    return _json({"ok": True, "slide": s.to_dict() if s else None})


async def api_blackout(request):
    body = await request.json()
    await request.app[HUB].set_blackout(bool(body.get("on", True)))
    return _json({"ok": True})


async def api_page(request):
    body = await request.json()
    await request.app[HUB].set_page(body.get("page", "next"))
    return _json({"ok": True, "page": request.app[HUB].page})


async def api_theme(request):
    body = await request.json()
    try:
        await request.app[HUB].set_theme(body.get("layout", "fullscreen"), body["theme"])
    except KeyError as exc:
        return _json({"error": str(exc)}, 400)
    return _json({"ok": True})


async def api_themes(request):
    return _json(request.app[HUB].themes)


async def api_latency(request):
    rec = request.app[HUB].recorder
    return _json({"summary": rec.summary(), "recent": [t.to_dict() for t in rec.traces[-20:]]})


async def api_obs(request):
    obs = request.app[OBS]
    if obs is None:
        return _json({"enabled": False})
    client, automation = obs
    return _json({"enabled": True, "status": client.status, "errors": automation.errors[-5:]})


def make_app(
    hub: DisplayHub | None = None,
    bible: BibleStore | None = None,
    token: str = "",
    obs: tuple[ObsClient, ObsAutomation] | None = None,
    console=None,
) -> web.Application:
    """The local web app. ``console``: a ConsoleHub, or True to make one (adds /console)."""
    app = web.Application(middlewares=[auth])
    app[HUB] = hub or DisplayHub()
    app[BIBLE] = bible if bible is not None else BibleStore.load_default()
    if console is not None and console is not False:
        from projector.console.hub import ConsoleHub
        from projector.console.server import add_console

        if console is True:
            console = ConsoleHub(app[HUB], app[BIBLE])
        add_console(app, console, token)
    app[TOKEN] = token
    app[OBS] = obs
    if obs is not None:
        client, automation = obs
        app[HUB].listeners.append(lambda msg: automation(client, msg))

        async def close_obs(app):
            await client.close()

        app.on_cleanup.append(close_obs)
    app.add_routes(
        [
            web.get("/", root),
            web.get("/display", page),
            web.get("/ws/display", display_ws),
            web.get("/api/state", api_state),
            web.post("/api/show", api_show),
            web.post("/api/show_text", api_show_text),
            web.post("/api/clear", api_clear),
            web.post("/api/undo", api_undo),
            web.post("/api/blackout", api_blackout),
            web.post("/api/page", api_page),
            web.post("/api/theme", api_theme),
            web.get("/api/themes", api_themes),
            web.get("/api/latency", api_latency),
            web.get("/api/obs", api_obs),
            web.static("/display/static", DISPLAY_DIR, show_index=False),
        ]
    )
    return app
