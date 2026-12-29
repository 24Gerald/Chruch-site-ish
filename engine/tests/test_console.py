import asyncio
import json

import pytest
from aiohttp.test_utils import TestClient, TestServer

from projector.bible.store import DEFAULT_ROOTS, BibleStore
from projector.console.hub import CommandError, ConsoleHub
from projector.console.search import Searcher
from projector.display.hub import DisplayHub
from projector.display.server import make_app
from projector.events import DetectedEvent

BIBLE = BibleStore.load(DEFAULT_ROOTS[0])
needs_bible = pytest.mark.skipif(not BIBLE.translations, reason="no Bible packs installed")


def run(coro):
    return asyncio.run(coro)


@needs_bible
def test_search_refs_and_words():
    s = Searcher(BIBLE)
    assert [r["ref"] for r in s.search("jn 3 16")["refs"]] == ["JHN.3.16"]
    assert [r["ref"] for r in s.search("1 cor 13:4-7")["refs"]] == ["1CO.13.4-7"]
    words = s.search("the lord is my shepherd", "KJV")
    assert words["refs"] == [] and words["verses"][0]["ref"] == "PSA.23.1"
    assert s.search("zzzqqq")["verses"] == []


@needs_bible
def test_commands_queue_preview_live_log(tmp_path):
    async def go():
        hub = DisplayHub()
        c = ConsoleHub(hub, BIBLE, log_dir=tmp_path)
        await c.command({"cmd": "preview_ref", "ref": "ROM.8.28"})
        assert hub.preview.ref == "ROM.8.28" and hub.live is None
        await c.command({"cmd": "go_live"})
        assert hub.live.ref == "ROM.8.28"
        q = await c.add_to_queue(DetectedEvent(1, "verse", "ROM.8.31", mode="queue", confidence=0.77, meta={"display": "Romans 8:31", "reasons": ["book and chapter from context"]}), heard="look at verse 31")
        q2 = await c.add_to_queue(DetectedEvent(2, "verse", "ROM.8.31", mode="queue", confidence=0.8, meta={"display": "Romans 8:31"}))
        assert [x.id for x in c.queue] == [q2.id]  # same reference again replaces the older entry
        await c.command({"cmd": "preview_queue", "id": q2.id})
        await c.command({"cmd": "go_live"})
        assert hub.live.source == "queue" and not c.queue  # previewed from the queue, taken live, done
        q3 = await c.add_to_queue(DetectedEvent(3, "verse", "ROM.8.31", mode="queue", confidence=0.8, meta={}))
        await c.command({"cmd": "show_queue", "id": q3.id})
        assert hub.live.ref == "ROM.8.31" and hub.live.source == "queue" and not c.queue
        with pytest.raises(CommandError):
            await c.command({"cmd": "show_queue", "id": q3.id})
        await c.command({"cmd": "live_in", "translation": "BSB"})
        assert hub.live.translation == "BSB" and hub.live.ref == "ROM.8.31"
        await c.command({"cmd": "undo"})
        assert hub.live.translation == "KJV"
        await c.command({"cmd": "blackout", "on": True})
        await c.command({"cmd": "clear"})
        await c.command({"cmd": "settings", "translation": "web"})
        assert c.settings.translation == "WEB"
        r = await c.command({"cmd": "show_ref", "ref": "JHN.3.16"})
        assert r["slide"]["translation"] == "WEB"
        with pytest.raises(CommandError):
            await c.command({"cmd": "settings", "translation": "NIV"})
        with pytest.raises(CommandError):
            await c.command({"cmd": "nope"})
        await asyncio.sleep(0.01)
        actions = [e["action"] for e in c.log if e["action"] not in ("queued", "superseded")]
        assert [e["action"] for e in c.log].count("superseded") == 1  # the repeated Romans 8:31 replaced the first
        assert actions == ["show", "show", "show", "show", "undo", "show", "blackout on", "clear", "show"]
        assert sum(1 for e in c.log if e["action"] == "queued") == 3
        q_shows = [e for e in c.log if e["action"] == "show" and e.get("source") == "queue"]
        assert all(e.get("qid") for e in q_shows)  # the report can match them to their queue entry
        assert [e.get("source") for e in c.log if e["action"] == "show"][:4] == ["operator", "queue", "queue", "operator"]
        lines = (next(tmp_path.glob("service-*.jsonl"))).read_text().splitlines()
        assert len(lines) == len(c.log) and json.loads(lines[1])["ref"] == "ROM.8.31"
        csv = c.log_csv()
        assert csv.splitlines()[0].startswith("time,action,title") and "Romans 8:31" in csv

    run(go())


@needs_bible
def test_console_websocket_end_to_end():
    async def go():
        hub = DisplayHub()
        console = ConsoleHub(hub, BIBLE, log_dir=None)
        app = make_app(hub=hub, bible=BIBLE, console=console)
        async with TestClient(TestServer(app)) as client:
            assert (await client.get("/console")).status == 200
            assert (await client.get("/console/static/console.js")).status == 200
            ws = await client.ws_connect("/ws/console")
            init = await ws.receive_json(timeout=2)
            assert init["type"] == "init" and {t["code"] for t in init["translations"]} >= {"KJV", "BSB"}
            await ws.send_json({"cmd": "search", "q": "ps 23", "req": 1})
            res = await ws.receive_json(timeout=5)
            assert res["ok"] and res["data"]["refs"][0]["ref"] == "PSA.23"
            await ws.send_json({"cmd": "show_ref", "ref": "PSA.23.1", "req": 2})
            got = {}
            for _ in range(4):
                m = await ws.receive_json(timeout=2)
                got[m["type"]] = m
                if {"result", "live", "log"} <= set(got):
                    break
            assert got["result"]["ok"] and got["live"]["slide"]["ref"] == "PSA.23.1" and got["log"]["entry"]["action"] == "show"
            await ws.send_json({"cmd": "show_ref", "ref": "nonsense", "req": 3})
            while True:
                m = await ws.receive_json(timeout=2)
                if m["type"] == "result":
                    break
            assert not m["ok"] and m["error"]
            r = await client.post("/api/command", json={"cmd": "clear"})
            assert (await r.json())["ok"]
            assert (await client.get("/api/log.csv")).status == 200
            health = await (await client.get("/api/health")).json()
            assert health["version"] and health["engine"] == console.engine_status and health["consoles"] == 1
            await ws.close()

    run(go())
