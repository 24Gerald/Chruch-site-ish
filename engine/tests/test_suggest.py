import asyncio
import hashlib

import numpy as np
import pytest

from projector.bench.corpus import Label
from projector.bench.score import aggregate, match_item
from projector.bible.pack import PackMeta, write_pack
from projector.bible.refs import overlaps
from projector.bible.store import BibleStore
from projector.events import DetectedEvent
from projector.suggest.lexical import Lexical, content_words
from projector.suggest.suggester import Suggester
from projector.suggest.vectors import VerseVectors

VERSES = [
    ("LUK", 15, 17, "And when he came to himself, he said, How many hired servants of my father's have bread enough and to spare"),
    ("LUK", 15, 18, "I will arise and go to my father, and will say unto him, Father, I have sinned"),
    ("LUK", 15, 20, "And he arose, and came to his father. But when he was yet a great way off, his father saw him, and ran, and kissed him"),
    ("ISA", 40, 31, "But they that wait upon the LORD shall renew their strength; they shall mount up with wings as eagles; they shall run, and not be weary"),
    ("JHN", 3, 16, "For God so loved the world, that he gave his only begotten Son"),
    ("GEN", 1, 1, "In the beginning God created the heaven and the earth"),
    ("NUM", 1, 1, "And the LORD spake unto Moses in the wilderness of Sinai, in the tabernacle of the congregation"),
]


class BagEmbedder:
    """Stand-in for the real model: hashed bag of content words (good enough to test the logic)."""

    model = "test-bag"

    def _vec(self, text):
        v = np.zeros(256, np.float32)
        for w in content_words(text):
            v[int(hashlib.md5(w.encode()).hexdigest(), 16) % 256] += 1
        return v / max(np.linalg.norm(v), 1e-9)

    def passages(self, texts):
        return np.vstack([self._vec(t) for t in texts])

    def query(self, text):
        return self._vec(text)


@pytest.fixture
def setup(tmp_path):
    meta = PackMeta.from_dict(dict(code="BSB", name="t", language="en", license="public-domain", source="t", redistributable=True))
    write_pack(tmp_path / "BSB", meta, VERSES)
    store = BibleStore.load(tmp_path)
    emb = BagEmbedder()
    vv = VerseVectors.build(store, emb, "BSB", progress=lambda m: None)
    return store, emb, vv


def test_overlap():
    assert overlaps("LUK.15.17-20", "LUK.15.18") and overlaps("LUK.15", "LUK.15.3") and overlaps("ROM.8.38-9.2", "ROM.9.1")
    assert not overlaps("LUK.15.17-20", "LUK.15.21") and not overlaps("LUK.15.1", "JHN.15.1")


def test_passages_are_searched(setup):
    store, emb, vv = setup
    assert len(vv.spans) > len(vv.refs)  # single verses + 2-4 verse passages
    hits = vv.search(emb.query("he came to himself and went to his father and his father saw him and ran and kissed him"), 5)
    assert any(r.startswith("LUK.15.") and "-" in r for r, _, _ in hits)


def test_suggests_allusion_not_small_talk_and_not_twice(setup):
    store, emb, vv = setup
    sg = Suggester(store, vv, emb, threshold=0.55)
    assert sg.update("Welcome everyone, please turn off your phones and the car park closes at noon.", "final", 1.0) == []
    evs = sg.update("Think of the son who came to himself, arose and went back to his father, and the father ran and kissed him.", "final", 5.0)
    assert evs and evs[0].type == "suggestion" and evs[0].mode == "suggest" and evs[0].ref.startswith("LUK.15")
    again = sg.update("Yes the father ran to the son and kissed him when he came to himself and went to his father.", "final", 10.0)
    assert not any(overlaps(e.ref, evs[0].ref) for e in again)  # not suggested twice


def test_called_verses_are_not_suggested(setup):
    store, emb, vv = setup
    sg = Suggester(store, vv, emb, threshold=0.55)
    sg.note_shown("ISA.40.31", 0.0)
    evs = sg.update("they that wait upon the Lord shall renew their strength, they shall mount up with wings as eagles", "final", 3.0)
    assert not any(overlaps(e.ref, "ISA.40.31") for e in evs)


def test_reading_aloud_is_flagged(setup):
    store, emb, vv = setup
    sg = Suggester(store, vv, emb, threshold=0.55)
    evs = sg.update("In the beginning God created the heaven and the earth, and that is where our story starts today.", "final", 2.0)
    gen = [e for e in evs if e.ref.startswith("GEN.1.1")]
    assert gen and gen[0].meta["reading"] is True


def test_no_suggestions_while_a_verse_is_called_by_name(setup):
    store, emb, vv = setup
    sg = Suggester(store, vv, emb, threshold=0.3)
    assert sg.update("Turn with me to Isaiah 40:31, they that wait upon the Lord shall renew their strength", "final", 2.0) == []


def test_words_only_fallback(setup):
    store, _, _ = setup
    sg = Suggester(store, None, None, lexical=Lexical(store, ["BSB"]), threshold=0.6)
    evs = sg.update("they that wait upon the Lord shall renew their strength and mount up with wings as eagles.", "final", 2.0)
    assert evs and evs[0].ref == "ISA.40.31"


def test_waits_for_the_end_of_a_sentence(setup):
    store, emb, vv = setup
    sg = Suggester(store, vv, emb, threshold=0.55)
    assert sg.update("they that wait upon the Lord shall renew", "final", 1.0) == []  # half a thought
    evs = sg.update("their strength, they shall mount up with wings as eagles.", "final", 4.0)
    assert evs and evs[0].ref.startswith("ISA.40")


def test_suggestion_scoring_by_overlap():
    labels = [Label(10.0, "suggestion", "LUK.15.17-20", "suggest")]
    det = [DetectedEvent(11.0, "suggestion", "LUK.15.18-20", mode="suggest"), DetectedEvent(12.0, "suggestion", "GEN.1.1", mode="suggest")]
    r = aggregate([match_item("x", labels, det)])["by_type"]["suggestion"]
    assert (r["tp"], r["fp"], r["unsafe_auto"]) == (1, 1, 0)


def test_console_suggestions(setup, tmp_path):
    from projector.console.hub import ConsoleHub
    from projector.display.hub import DisplayHub

    store, _, _ = setup

    async def go():
        hub = DisplayHub()
        c = ConsoleHub(hub, store, log_dir=None)
        item = await c.add_suggestion(DetectedEvent(1.0, "suggestion", "LUK.15.17-20", mode="suggest", confidence=0.7, meta={"heard": "came to himself", "reading": False}))
        assert item["display"] == "Luke 15:17–20" and "came to himself" in item["text"] and hub.live is None  # never shown by itself
        await c.command({"cmd": "preview_suggestion", "id": item["id"]})
        assert hub.preview.ref == "LUK.15.17-20" and hub.live is None
        await c.command({"cmd": "show_suggestion", "id": item["id"]})
        assert hub.live.ref == "LUK.15.17-20" and hub.live.source == "suggestion" and not c.suggestions
        i2 = await c.add_suggestion(DetectedEvent(2.0, "suggestion", "ISA.40.31", mode="suggest", confidence=0.6, meta={}))
        await c.command({"cmd": "dismiss_suggestion", "id": i2["id"]})
        assert [e["action"] for e in c.log if "sugg" in e["action"] or e.get("source") == "suggestion"] == ["suggested", "show", "suggested", "suggestion dismissed"]

    asyncio.run(go())
