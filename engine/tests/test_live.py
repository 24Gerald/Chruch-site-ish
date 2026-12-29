import asyncio

from projector.bible.pack import PackMeta, write_pack
from projector.bible.store import BibleStore
from projector.console.hub import ConsoleHub
from projector.display.hub import DisplayHub
from projector.events import DetectedEvent
from projector.live import Engine


class _Rec:
    def start_speech(self, t): ...
    def feed(self, s, t): return []
    def end_speech(self, t): return []


def _bible(tmp_path):
    meta = PackMeta.from_dict(dict(code="KJV", name="KJV", language="en", license="public-domain", source="t", redistributable=True))
    rows = [("PSA", 91, v, f"psalm 91 verse {v}") for v in range(1, 6)] + [("JHN", 3, 16, "For God so loved")]
    write_pack(tmp_path / "KJV", meta, rows)
    return BibleStore.load(tmp_path)


def test_auto_queue_and_in_place_updates(tmp_path):
    async def go():
        hub = DisplayHub()
        console = ConsoleHub(hub, _bible(tmp_path), log_dir=None)
        eng = Engine(console, _Rec(), asyncio.get_running_loop())
        await eng.handle(DetectedEvent(1.0, "verse", "PSA.91.1", mode="auto", confidence=0.9, meta={}))
        assert hub.live.ref == "PSA.91.1" and hub.live.source == "auto"
        # the range grows while it's on screen: replaced in place
        await eng.handle(DetectedEvent(2.0, "verse", "PSA.91.1-4", mode="auto", meta={"replaces": "PSA.91.1"}))
        assert hub.live.ref == "PSA.91.1-4" and len(hub.live.verses) == 4
        # a translation call for what's live, even if the update itself is only "queue" confidence
        await eng.handle(DetectedEvent(3.0, "verse", "PSA.91.1-4", mode="queue", translation="NIV", meta={"replaces": "PSA.91.1-4"}))
        assert hub.live.translation == "KJV"  # NIV not installed: nothing would change, so no re-show
        # less certain: queued, screen untouched
        await eng.handle(DetectedEvent(4.0, "verse", "PSA.91.5", mode="queue", meta={"display": "stale label"}), heard="go to the next verse")
        assert hub.live.ref == "PSA.91.1-4" and [q.display for q in console.queue] == ["Psalm 91:5"]
        assert console.queue[0].heard == "go to the next verse"
        # auto-projection switched off from the console: everything queued
        await console.command({"cmd": "settings", "auto": False})
        await eng.handle(DetectedEvent(5.0, "verse", "JHN.3.16", mode="auto", meta={}))
        assert hub.live.ref == "PSA.91.1-4" and console.queue[0].ref == "JHN.3.16"
        await asyncio.sleep(0.01)
        assert [e["action"] for e in console.log if e["action"] == "show"] == ["show", "show"]
        queued = [e for e in console.log if e["action"] == "queued"]
        assert [e["ref"] for e in queued] == ["PSA.91.5", "JHN.3.16"] and queued[1].get("would_auto") is True
        assert console.log[0]["source"] == "auto"

    asyncio.run(go())


def test_detection_off_keeps_transcript(tmp_path):
    async def go():
        hub = DisplayHub()
        console = ConsoleHub(hub, _bible(tmp_path), log_dir=None)
        eng = Engine(console, _Rec(), asyncio.get_running_loop())
        console.settings.detection = False

        class U:
            kind, text, words, meta, emitted_at, t1 = "final", "turn to John 3:16 now", [1], {}, 1.0, 1.0

        eng._on_update(U())
        await asyncio.sleep(0.05)
        assert list(console.transcript) == ["turn to John 3:16 now"] and hub.live is None

    asyncio.run(go())


def test_song_recognised_queued_then_followed(tmp_path):
    from projector.songs.library import SongLibrary

    async def go():
        hub = DisplayHub()
        lib = SongLibrary.load()
        console = ConsoleHub(hub, _bible(tmp_path), log_dir=None, songs=lib)
        console.settings.song_lines = 2
        eng = Engine(console, _Rec(), asyncio.get_running_loop())
        t = 0.0

        async def sing(text):
            nonlocal t
            t += 4.0
            for ev in eng.songs.update(text, "final", t):
                await eng.handle(ev, heard=text)
            await asyncio.sleep(0)

        await sing("Amazing grace how sweet the sound")
        assert console.queue and console.queue[0].ref == "song:amazing-grace" and console.queue[0].display == "♪ Amazing Grace"
        assert hub.live is None  # a recognised song waits for the operator
        await sing("that saved a wretch like me")
        await sing("I once was lost but now am found")
        await console.command({"cmd": "show_queue", "id": console.queue[0].id})
        await asyncio.sleep(0.01)
        assert hub.live.ref == "song:amazing-grace" and hub.page == 1  # jumped to where the singing is
        await sing("was blind but now I see")  # end of the slide: moves on to verse 2
        assert hub.page == 2
        await sing("twas grace that taught my heart to fear")
        assert hub.page == 2
        await console.command({"cmd": "page", "page": 0})  # operator goes back by hand
        await sing("that saved a wretch like me")
        assert hub.page == 1  # follows on from the operator's choice
        # verse calls during a live song are only queued
        from projector.events import DetectedEvent

        await eng.handle(DetectedEvent(1.0, "verse", "JHN.3.16", mode="auto", confidence=0.95, meta={}))
        assert hub.live.ref == "song:amazing-grace" and console.queue[0].ref == "JHN.3.16"

    asyncio.run(go())
