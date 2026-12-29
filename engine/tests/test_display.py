import asyncio
import json

import pytest
from aiohttp import WSMsgType, web
from aiohttp.test_utils import TestClient, TestServer

from projector.bible.pack import PackMeta, write_pack
from projector.bible.store import BibleStore
from projector.display.hub import DisplayHub
from projector.display.obs import ObsAutomation, ObsClient, ObsError, auth_string
from projector.display.server import make_app
from projector.display.slides import passage_slide, text_slide
from projector.display.themes import load_themes


def run(coro):
    return asyncio.run(coro)


@pytest.fixture
def bible(tmp_path):
    meta = PackMeta.from_dict(dict(code="KJV", name="KJV", language="en", license="public-domain", source="t", redistributable=True, attribution=""))
    write_pack(tmp_path / "KJV", meta, [("JHN", 3, 16, "For God so loved the world"), ("JHN", 3, 17, "For God sent not his Son"), ("PSA", 23, 1, "The LORD is my shepherd")])
    return BibleStore.load(tmp_path)


# ------------------------------------------------------------------ slides / themes
def test_passage_slide(bible):
    s = passage_slide(bible.get("JHN.3.16-17"), bible.meta("KJV"), requested="NIV")
    assert s.title == "John 3:16–17" and [v["n"] for v in s.verses] == [16, 17]
    assert "NIV is not installed" in s.note
    assert passage_slide(bible.get("PSA.23.1")).title == "Psalm 23:1"
    t = text_slide("Welcome", "Para one\n\nPara two")
    assert [v["text"] for v in t.verses] == ["Para one", "Para two"]


def test_themes_load_and_fill_defaults():
    themes = load_themes()
    assert {"classic", "modern", "high-contrast", "lower-third"} <= set(themes)
    for t in themes.values():
        assert t["min_font_vh"] <= t["font_size_vh"] <= t["max_font_vh"]
        assert "background" in t and "fade_ms" in t
    assert themes["lower-third"]["background"] == "transparent"


# ------------------------------------------------------------------ server + display websocket
async def _with_client(bible, fn, **kw):
    hub = DisplayHub()
    app = make_app(hub=hub, bible=bible, **kw)
    async with TestClient(TestServer(app)) as client:
        return await fn(client, hub)


async def _display(client, layout="fullscreen"):
    ws = await client.ws_connect("/ws/display")
    await ws.send_json({"type": "hello", "layout": layout, "w": 1920, "h": 1080})
    state = await ws.receive_json(timeout=2)
    return ws, state


def test_display_gets_state_then_live_updates(bible):
    async def go(client, hub):
        ws, state = await _display(client)
        assert state["type"] == "state" and state["slide"] is None and "classic" in state["themes"]
        r = await client.post("/api/show", json={"ref": "JHN.3.16-17", "translation": "KJV"})
        assert (await r.json())["ok"]
        msg = await ws.receive_json(timeout=2)
        assert msg["type"] == "show" and msg["slide"]["ref"] == "JHN.3.16-17"
        await ws.send_json({"type": "ack", "id": msg["slide"]["id"], "page": 0, "pages": 1})
        await asyncio.sleep(0.05)
        lat = await (await client.get("/api/latency")).json()
        assert "display_ack" in lat["summary"]["stages_ms"]
        for path, body, expect in [
            ("/api/page", {"page": "next"}, "page"),
            ("/api/blackout", {"on": True}, "blackout"),
            ("/api/clear", {}, "clear"),
            ("/api/undo", {}, "show"),
            ("/api/theme", {"layout": "fullscreen", "theme": "modern"}, "theme"),
        ]:
            assert (await client.post(path, json=body)).status == 200
            assert (await ws.receive_json(timeout=2))["type"] == expect
        # a display that connects now gets what is live
        ws2, state2 = await _display(client, "lower-third")
        assert state2["slide"]["ref"] == "JHN.3.16-17" and state2["blackout"] is True
        status = await (await client.get("/api/state")).json()
        assert {d["layout"] for d in status["displays"]} == {"fullscreen", "lower-third"}
        await ws.close()
        await ws2.close()

    run(_with_client(bible, go))


def test_errors_and_fallback(bible):
    async def go(client, hub):
        assert (await client.post("/api/show", json={"ref": "John 3:16"})).status == 400
        assert (await client.post("/api/show", json={"ref": "GEN.1.1"})).status == 404
        r = await (await client.post("/api/show", json={"ref": "JHN.3.16", "translation": "NIV"})).json()
        assert r["slide"]["translation"] == "KJV" and "NIV is not installed" in r["slide"]["note"]
        assert (await client.post("/api/theme", json={"theme": "nope"})).status == 400

    run(_with_client(bible, go))


def test_token_protects_control_but_not_display(bible):
    async def go(client, hub):
        assert (await client.post("/api/clear", json={})).status == 401
        assert (await client.post("/api/clear", json={}, headers={"X-Token": "s3cret"})).status == 200
        assert (await client.get("/api/state")).status == 200
        ws, state = await _display(client)
        assert state["type"] == "state"
        await ws.close()

    run(_with_client(bible, go, token="s3cret"))


def test_display_page_and_assets_are_served(bible):
    async def go(client, hub):
        page = await client.get("/display?layout=lower-third")
        assert page.status == 200 and "display.js" in await page.text()
        assert (await client.get("/display/static/display.js")).status == 200
        assert (await client.get("/display/static/display.css")).status == 200

    run(_with_client(bible, go))


# ------------------------------------------------------------------ OBS
def fake_obs(password=None):
    """A tiny obs-websocket v5 server: hello / identify (+auth) / scene requests."""
    scenes = {"current": "Camera", "list": ["Camera", "Scripture", "Main"], "items": {("Main", "Overlay"): [7, False]}}

    async def handler(request):
        ws = web.WebSocketResponse(protocols=("obswebsocket.json",))
        await ws.prepare(request)
        hello = {"obsWebSocketVersion": "5.5.0", "rpcVersion": 1}
        if password:
            hello["authentication"] = {"challenge": "chal", "salt": "salt"}
        await ws.send_json({"op": 0, "d": hello})
        ident = await ws.receive_json()
        if password and ident["d"].get("authentication") != auth_string(password, "salt", "chal"):
            await ws.close(code=4009)
            return ws
        await ws.send_json({"op": 2, "d": {"negotiatedRpcVersion": 1}})
        async for msg in ws:
            if msg.type != WSMsgType.TEXT:
                continue
            d = json.loads(msg.data)["d"]
            rt, data, out, ok = d["requestType"], d.get("requestData", {}), {}, True
            if rt == "GetSceneList":
                out = {"scenes": [{"sceneName": n} for n in scenes["list"]]}
            elif rt == "GetCurrentProgramScene":
                out = {"currentProgramSceneName": scenes["current"]}
            elif rt == "SetCurrentProgramScene":
                ok = data["sceneName"] in scenes["list"]
                if ok:
                    scenes["current"] = data["sceneName"]
            elif rt == "GetSceneItemId":
                item = scenes["items"].get((data["sceneName"], data["sourceName"]))
                ok, out = item is not None, {"sceneItemId": item[0]} if item else {}
            elif rt == "SetSceneItemEnabled":
                for k, v in scenes["items"].items():
                    if v[0] == data["sceneItemId"]:
                        v[1] = data["sceneItemEnabled"]
            await ws.send_json({"op": 7, "d": {"requestType": rt, "requestId": d["requestId"], "requestStatus": {"result": ok, "code": 100 if ok else 600, "comment": None if ok else "not found"}, "responseData": out}})
        return ws

    app = web.Application()
    app.router.add_get("/", handler)
    return app, scenes


def test_obs_scene_switching_with_password():
    async def go():
        app, scenes = fake_obs(password="pw")
        async with TestServer(app) as srv:
            url = f"ws://{srv.host}:{srv.port}/"
            bad = ObsClient(url, password="wrong", timeout_s=1)
            with pytest.raises(ObsError):
                await bad.connect()
            await bad.close()
            obs = ObsClient(url, password="pw")
            assert await obs.scenes() == ["Camera", "Scripture", "Main"]
            auto = ObsAutomation(show_scene="Scripture")
            await auto(obs, {"type": "show"})
            assert scenes["current"] == "Scripture"
            await auto(obs, {"type": "clear"})
            assert scenes["current"] == "Camera"  # back to where we were
            overlay = ObsAutomation(overlay_scene="Main", overlay_source="Overlay")
            await overlay(obs, {"type": "show"})
            assert scenes["items"][("Main", "Overlay")][1] is True
            await overlay(obs, {"type": "clear"})
            assert scenes["items"][("Main", "Overlay")][1] is False
            missing = ObsAutomation(show_scene="Nope")
            await missing(obs, {"type": "show"})
            assert missing.errors and "failed" in missing.errors[0]
            await obs.close()

    run(go())


def test_obs_down_never_blocks_the_display(bible):
    async def go():
        obs = ObsClient("ws://127.0.0.1:9", timeout_s=0.5)  # nothing listens on port 9
        auto = ObsAutomation(show_scene="Scripture")
        hub = DisplayHub()
        app = make_app(hub=hub, bible=bible, obs=(obs, auto))
        async with TestClient(TestServer(app)) as client:
            ws, _ = await _display(client)
            t0 = asyncio.get_running_loop().time()
            r = await client.post("/api/show", json={"ref": "JHN.3.16"})
            assert r.status == 200 and (await ws.receive_json(timeout=2))["type"] == "show"
            assert asyncio.get_running_loop().time() - t0 < 0.3
            for _ in range(40):  # the failed connect is reported in the background (bounded by timeout_s)
                if auto.errors:
                    break
                await asyncio.sleep(0.05)
            assert auto.errors and "can't reach OBS" in auto.errors[0]
            status = await (await client.get("/api/obs")).json()
            assert status["enabled"] and "can't reach" in status["status"]
            await ws.close()

    run(go())
