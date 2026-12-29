"""Checks on the real translation packs in data/bibles (skipped if none are installed)."""

import time

import pytest

from projector.bible.pack import read_verses
from projector.bible.refs import Ref
from projector.bible.store import DEFAULT_ROOTS, BibleStore

store = BibleStore.load(DEFAULT_ROOTS[0])
pytestmark = pytest.mark.skipif(not store.translations, reason="no packs in data/bibles")

SHIPPED = ["ASV", "BSB", "KJV", "MSB", "WEB"]


def test_all_free_translations_installed_and_complete():
    assert set(SHIPPED) <= set(store.translations)
    for code in SHIPPED:
        m = store.meta(code)
        assert m.redistributable and m.license == "public-domain"
        assert 31_000 <= m.verse_count <= 31_200, (code, m.verse_count)


@pytest.mark.parametrize("code", SHIPPED)
def test_well_known_verses(code):
    assert "loved the world" in store.get("JHN.3.16", code).text
    assert store.get("PSA.23", code).verses[-1][1] == 6
    assert len(store.get("PSA.119", code).verses) == 176
    assert store.get("REV.22.21", code).found


@pytest.mark.parametrize("code", SHIPPED)
def test_no_stray_spaces_before_punctuation(code):
    import re

    bad = [f"{b}.{c}.{v}" for b, c, v, t in read_verses(DEFAULT_ROOTS[0] / code) if re.search(r"\s[,.;:!?]", t)]
    assert not bad, bad[:5]


def test_modern_omissions_reported_not_crashing():
    p = store.get("MAT.17.20-22", "BSB")
    assert p.missing == ["MAT.17.21"] and len(p.verses) == 2
    assert store.get("MAT.17.21", "KJV").found


def test_real_lookup_speed():
    refs = [Ref.parse(r) for r in ("JHN.3.16", "ROM.8.28-39", "PSA.23", "GEN.1.1", "1CO.13.4-7")] * 2000
    t0 = time.perf_counter_ns()
    for i, r in enumerate(refs):
        store.get(r, SHIPPED[i % 5])
    assert (time.perf_counter_ns() - t0) / len(refs) / 1e6 < 1.0
