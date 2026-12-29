import json
import time
from pathlib import Path

import pytest

from projector.bible.__main__ import main as bible_cli
from projector.bible.aliases import match_book, match_translation, resolve_book, tokenize
from projector.bible.books import BOOKS
from projector.bible.importers import ImportReport, import_lines, import_vpl, parse_usfm
from projector.bible.pack import PackMeta, read_verses, write_pack
from projector.bible.refs import Ref
from projector.bible.store import BibleStore, TranslationUnavailable
from projector.bible.versification import scheme

USFM_JHN = r"""\id JHN Fixture
\h John
\toc1 The Gospel According to John
\mt1 John
\c 3
\s1 Jesus and Nicodemus
\p
\v 16 For \w God|strong="G2316"\w* so loved\f + \fr 3:16 \ft Or \fq so much\f* the world,
\q1 that he gave his only Son.\x - \xo 3:16 \xt Rom 5:8\x*
\v 17 For God did not send his Son.
\v 18-19 Bridged text.
\c 4
\p
\v 1 Now when Jesus learned.
"""


def meta(code="TST", **kw):
    d = dict(code=code, name="Test", language="en", license="public-domain", source="test", redistributable=True)
    d.update(kw)
    return PackMeta.from_dict(d)


# ---------------------------------------------------------------- books / aliases
def test_book_table():
    assert len(BOOKS) == 66 and sum(b.chapters for b in BOOKS) == 1189
    assert [b.code for b in BOOKS if b.single_chapter] == ["OBA", "PHM", "2JN", "3JN", "JUD"]


@pytest.mark.parametrize(
    "spoken,code",
    [
        ("John", "JHN"), ("first John", "1JN"), ("1st john", "1JN"), ("I John", "1JN"), ("3 John", "3JN"),
        ("second Corinthians", "2CO"), ("2 Cor.", "2CO"), ("Song of Solomon", "SNG"), ("songs", "SNG"),
        ("psalm", "PSA"), ("Psalms", "PSA"), ("Revelations", "REV"), ("Phillipians", "PHP"),
        ("Philemon", "PHM"), ("the book of Romans", "ROM"), ("the gospel according to Luke", "LUK"),
        ("the letter to the Hebrews", "HEB"), ("Acts of the Apostles", "ACT"), ("Zachariah", "ZEC"),
        ("first book of kings", "1KI"), ("Jude", "JUD"), ("Judges", "JDG"),
    ],
)
def test_resolve_book(spoken, code):
    assert resolve_book(spoken) == code


def test_every_book_resolves_by_name_and_code():
    for b in BOOKS:
        assert resolve_book(b.name) == b.code
        assert resolve_book(b.code) == b.code


def test_match_book_takes_longest():
    toks = tokenize("turn to first John chapter 1")
    assert match_book(toks, 2) == ("1JN", 2)
    toks = tokenize("Song of Solomon 2:1")
    assert match_book(toks, 0) == ("SNG", 3)
    assert match_book(tokenize("hello"), 0) is None


def test_john_one_is_the_gospel():
    # "John 1" is chapter 1 of John, never 1 John
    assert match_book(tokenize("john 1 1"), 0) == ("JHN", 1)


def test_translation_names():
    assert match_translation(tokenize("the King James"), 1) == ("KJV", 2)
    assert match_translation(tokenize("new king james version"), 0) == ("NKJV", 4)
    assert match_translation(tokenize("NIV"), 0) == ("NIV", 1)


# ---------------------------------------------------------------- refs
def test_ref_parse_and_display():
    assert str(Ref.parse("jhn.3.16")) == "JHN.3.16"
    r = Ref.parse("ROM.8.38-9.2")
    assert (r.chapter, r.verse, r.end_chapter, r.end_verse) == (8, 38, 9, 2)
    assert r.display() == "Romans 8:38–9:2"
    assert Ref.parse("PSA.23").display() == "Psalms 23"
    assert Ref.parse("JHN.3.16-16") == Ref.parse("JHN.3.16")
    for bad in ("JHN.22.1", "XYZ.1.1", "JHN.3.18-16", "John 3:16"):
        with pytest.raises((ValueError, KeyError)):
            Ref.parse(bad)


# ---------------------------------------------------------------- importers
def test_usfm_strips_notes_tags_and_headings():
    rep = ImportReport()
    verses = list(parse_usfm(USFM_JHN, rep))
    assert verses[0] == ("JHN", 3, 16, "For God so loved the world, that he gave his only Son.")
    assert verses[1] == ("JHN", 3, 17, "For God did not send his Son.")
    assert verses[2] == ("JHN", 3, 18, "Bridged text.")
    assert verses[3] == ("JHN", 4, 1, "Now when Jesus learned.")
    assert rep.joined == ["JHN.3.19"]


def test_usfm_no_space_before_punctuation_after_markers():
    rep = ImportReport()
    src = "\\id PSA\n\\c 91\n\\v 2 I will say of the \\nd LORD\\nd* , He is my refuge.\n"
    assert list(parse_usfm(src, rep))[0][3] == "I will say of the LORD, He is my refuge."


def test_usfm_skips_apocrypha():
    rep = ImportReport()
    assert list(parse_usfm("\\id TOB\n\\c 1\n\\v 1 x", rep)) == []
    assert rep.skipped_books == {"TOB"}


def test_lines_and_vpl(tmp_path: Path):
    f = tmp_path / "bsb.txt"
    f.write_text("Berean Standard Bible\nVerse\tText\nGenesis 1:1\tIn the beginning.\n1 John 4:8\tGod is love.\nGenesis 1:1\tdup\n")
    rep = ImportReport()
    assert import_lines(f, rep) == [("GEN", 1, 1, "In the beginning."), ("1JN", 4, 8, "God is love.")]
    assert len(rep.unparsed_lines) == 2 and rep.duplicates == ["GEN.1.1"]
    g = tmp_path / "vpl.txt"
    g.write_text("GEN 1:1 In the beginning.\nTOB 1:1 skip\n")
    rep = ImportReport()
    assert import_vpl(g, rep) == [("GEN", 1, 1, "In the beginning.")]


# ---------------------------------------------------------------- pack + store
@pytest.fixture
def store(tmp_path: Path) -> BibleStore:
    write_pack(
        tmp_path / "KJV",
        meta("KJV"),
        [
            ("JHN", 3, 17, "For God sent not his Son"),
            ("JHN", 3, 16, "For God so loved the world"),
            ("MAT", 17, 21, "Howbeit this kind goeth not out"),
            ("MAT", 17, 20, "verse twenty"),
            ("MAT", 17, 22, "verse twenty-two"),
            ("3JN", 1, 14, "But I trust I shall shortly see thee"),
            ("ROM", 8, 39, "Nor height, nor depth"),
            ("ROM", 9, 1, "I say the truth in Christ"),
        ],
    )
    write_pack(
        tmp_path / "BSB",
        meta("BSB"),
        [("MAT", 17, 20, "b20"), ("MAT", 17, 22, "b22"), ("3JN", 1, 14, "b14"), ("3JN", 1, 15, "b15")],
    )
    m = meta("HEB", versification="hebrew")
    write_pack(tmp_path / "HEB", m, [("MAL", 3, 19, "For behold the day cometh")])
    return BibleStore.load(tmp_path)


def test_pack_roundtrip_is_deterministic(tmp_path: Path):
    rows = [("GEN", 1, 2, "b"), ("GEN", 1, 1, "a\tx")]
    m1 = write_pack(tmp_path / "A", meta("A"), rows)
    b1 = (tmp_path / "A" / "verses.tsv.gz").read_bytes()
    m2 = write_pack(tmp_path / "A", meta("A"), rows)
    assert (tmp_path / "A" / "verses.tsv.gz").read_bytes() == b1 and m1.sha256 == m2.sha256
    assert list(read_verses(tmp_path / "A")) == [("GEN", 1, 1, "a x"), ("GEN", 1, 2, "b")]


def test_get_verse_range_and_cross_chapter(store: BibleStore):
    assert store.translations == ["BSB", "HEB", "KJV"] and store.default == "KJV"
    assert store.get("JHN.3.16").text == "For God so loved the world"
    assert [v for _, v, _ in store.get("JHN.3.16-17").verses] == [16, 17]
    p = store.get("ROM.8.39-9.1")
    assert [(c, v) for c, v, _ in p.verses] == [(8, 39), (9, 1)]


def test_missing_verses_are_reported(store: BibleStore):
    p = store.get("MAT.17.20-22", "BSB")
    assert [v for _, v, _ in p.verses] == [20, 22] and p.missing == ["MAT.17.21"]
    assert not store.get("3JN.1.15", "KJV").found
    assert store.compare("BSB", "KJV")["only_in_BSB"] == ["3JN.1.15"]


def test_translation_fallback(store: BibleStore):
    assert store.resolve("bsb") == ("BSB", False)
    assert store.resolve("NIV") == ("KJV", True)
    assert store.resolve(None) == ("KJV", False)
    with pytest.raises(TranslationUnavailable):
        store.get("JHN.3.16", "NIV")


def test_versification_conversion(store: BibleStore):
    assert store.convert(Ref.parse("MAL.4.1"), "KJV", "HEB") == Ref.parse("MAL.3.19")
    assert store.get(store.convert(Ref.parse("MAL.4.1"), "KJV", "HEB"), "HEB").found
    heb = scheme("hebrew")
    assert heb.to_canonical("JOL", 3, 1) == (2, 28)
    assert heb.to_canonical("PSA", 51, 3) == (51, 1)
    for bk, c, v in [("JOL", 2, 30), ("MAL", 4, 6), ("PSA", 3, 8), ("GEN", 31, 55), ("JHN", 3, 16)]:
        assert heb.to_canonical(bk, *heb.from_canonical(bk, c, v)) == (c, v)


def test_lookup_under_one_ms_on_full_size_pack(tmp_path: Path):
    rows = [(b.code, c, v, f"text of {b.code} {c}:{v} " * 3) for b in BOOKS for c in range(1, b.chapters + 1) for v in range(1, 27)]
    write_pack(tmp_path / "BIG", meta("BIG"), rows)
    t0 = time.perf_counter()
    store = BibleStore.load(tmp_path)
    assert time.perf_counter() - t0 < 3.0
    refs = [Ref(b.code, 1 + i % b.chapters, 1 + i % 26) for i, b in enumerate(BOOKS * 100)]
    t0 = time.perf_counter_ns()
    for r in refs:
        assert store.get(r, "BIG").found
    per_ms = (time.perf_counter_ns() - t0) / len(refs) / 1e6
    assert per_ms < 1.0, per_ms


def test_cli_refuses_licensed_pack_in_git_folder(tmp_path: Path, capsys):
    src = tmp_path / "x.txt"
    src.write_text("GEN 1:1 x\n")
    m = tmp_path / "m.json"
    m.write_text(json.dumps(dict(code="NIV", name="NIV", language="en", license="licensed", source="t", redistributable=False)))
    from projector.bible.store import DEFAULT_ROOTS

    assert bible_cli(["import", "vpl", str(src), "--meta", str(m), "--out", str(DEFAULT_ROOTS[0])]) == 2
    assert bible_cli(["import", "vpl", str(src), "--meta", str(m), "--out", str(tmp_path / "lic")]) == 0
    assert (tmp_path / "lic" / "NIV" / "pack.json").exists()
