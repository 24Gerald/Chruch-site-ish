import asyncio

from projector.bible.pack import PackMeta, write_pack
from projector.bible.store import BibleStore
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
        eng = Engine(hub, _bible(tmp_path), _Rec(), asyncio.get_running_loop())
        await eng.handle(DetectedEvent(1.0, "verse", "PSA.91.1", mode="auto", meta={}))
        assert hub.live.ref == "PSA.91.1"
        # the range grows while it's on screen: replaced in place
        await eng.handle(DetectedEvent(2.0, "verse", "PSA.91.1-4", mode="auto", meta={"replaces": "PSA.91.1"}))
        assert hub.live.ref == "PSA.91.1-4" and len(hub.live.verses) == 4
        # a translation call for what's live, even if the update itself is only "queue" confidence
        await eng.handle(DetectedEvent(3.0, "verse", "PSA.91.1-4", mode="queue", translation="NIV", meta={"replaces": "PSA.91.1-4"}))
        assert hub.live.translation == "KJV" and "NIV is not installed" in hub.live.note
        # less certain: queued, screen untouched
        await eng.handle(DetectedEvent(4.0, "verse", "PSA.91.5", mode="queue", meta={"display": "Psalms 91:5"}))
        assert hub.live.ref == "PSA.91.1-4" and [q.display for q in eng.queue] == ["Psalms 91:5"]
        # auto-projection switched off: everything queued
        eng.auto = False
        await eng.handle(DetectedEvent(5.0, "verse", "JHN.3.16", mode="auto", meta={}))
        assert hub.live.ref == "PSA.91.1-4" and eng.queue[-1].event.ref == "JHN.3.16"

    asyncio.run(go())
