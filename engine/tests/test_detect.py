import pytest

from projector.bible.store import BibleStore
from projector.detect.detector import ReferenceDetector, chapter_len_from_store
from projector.detect.parser import Candidate, Context, Parser, TranslationMention
from projector.detect.tokens import parse_number, tokenize
from projector.events import TranscriptSegment

CHAPTER_LEN = chapter_len_from_store()
needs_bible = pytest.mark.skipif(CHAPTER_LEN is None, reason="no Bible packs installed")


def refs(text, ctx=None, chapter_len=CHAPTER_LEN):
    out = Parser(chapter_len).parse(tokenize(text), ctx or Context(), now=0.0)
    return [str(c.ref) for c in out if isinstance(c, Candidate)]


# ------------------------------------------------------------------ numbers
@pytest.mark.parametrize(
    "text,value",
    [("16", 16), ("sixteen", 16), ("twenty three", 23), ("one hundred and nineteen", 119), ("a hundred", 100),
     ("one fifty", 1), ("one oh five", 105), ("ninety", 90), ("hundred", None)],
)
def test_numbers(text, value):
    r = parse_number(tokenize(text), 0)
    assert (r[0] if r else None) == value


# ------------------------------------------------------------------ explicit references
@pytest.mark.parametrize(
    "text,expected",
    [
        ("turn with me to John 3:16", ["JHN.3.16"]),
        ("John 3.16 for God so loved", ["JHN.3.16"]),
        ("John 3-16.", ["JHN.3.16"]),
        ("John three sixteen", ["JHN.3.16"]),
        ("Romans chapter 8 verse 28", ["ROM.8.28"]),
        ("Romans 8, verse 28", ["ROM.8.28"]),
        ("Romans chapter eight verse twenty eight", ["ROM.8.28"]),
        ("1 Corinthians 13:4-7", ["1CO.13.4-7"]),
        ("1 Corinthians 13-4-7, tells us", ["1CO.13.4-7"]),
        ("first Corinthians thirteen four through seven", ["1CO.13.4-7"]),
        ("John 3:16 and 17", ["JHN.3.16-17"]),
        ("John 3:16 and 1 John 4:8", ["JHN.3.16", "1JN.4.8"]),
        ("verses 16 to 18", []),  # no context
        ("Psalm 23", ["PSA.23"]),
        ("Psalm one hundred and nineteen verse one oh five", ["PSA.119.105"]),
        ("Psalms 119 105", ["PSA.119.105"]),
        ("Jude 3", ["JUD.1.3"]),
        ("Jude 1:24", ["JUD.1.24"]),
        ("Philemon verse 6", ["PHM.1.6"]),
        ("Romans 8:38 to 9:2", ["ROM.8.38-9.2"]),
        ("the gospel of John chapter 1 verse 1", ["JHN.1.1"]),
        ("Song of Solomon 2:4", ["SNG.2.4"]),
        ("Revelation 22:21", ["REV.22.21"]),
        ("second Timothy 3:16", ["2TI.3.16"]),
        ("Hebrews eleven one", ["HEB.11.1"]),
    ],
)
@needs_bible
def test_explicit(text, expected):
    assert refs(text) == expected


@needs_bible
def test_validation_against_bible():
    assert refs("John 22:1") == []  # John has 21 chapters
    assert refs("John 3:99") == ["JHN.3"]  # verse doesn't exist: falls back to the chapter, low confidence
    c = Parser(CHAPTER_LEN).parse(tokenize("John 3:99"), Context())[0]
    assert c.confidence < 0.5
    assert refs("Psalm 23:1-99") == ["PSA.23.1-6"]  # range trimmed to the chapter


def test_ordinary_words_are_not_references():
    for text in ("I gave him 5 dollars", "mark my words 3 times", "we sang verse 2", "the message of the cross",
                 "a web of lies", "one more time", "John and Mary came"):
        assert refs(text, chapter_len=lambda b, c: 0) == [], text


def test_ambiguous_names_lower_confidence():
    p = Parser()
    strong = p.parse(tokenize("Mark 5:1"), Context())[0]
    weak = p.parse(tokenize("Mark 5"), Context())[0]
    cued = p.parse(tokenize("turn to Mark 5:1"), Context())[0]
    assert weak.confidence < 0.5 < strong.confidence < cued.confidence


# ------------------------------------------------------------------ context
@needs_bible
def test_context_references():
    ctx = Context(book="ROM", chapter=8, verse=28, t=0.0)
    assert refs("look at verse 31", ctx) == ["ROM.8.31"]
    assert refs("verses 38 and 39", ctx) == ["ROM.8.38-39"]
    assert refs("verse 31 of that same chapter", ctx) == ["ROM.8.31"]
    assert refs("chapter 12 verse 1", ctx) == ["ROM.12.1"]
    assert refs("the next verse", ctx) == ["ROM.8.29"]
    assert refs("verse 9 of John 3") == ["JHN.3.9"]
    old = Context(book="ROM", chapter=8, verse=28, t=-10_000)
    assert refs("verse 31", old) == []  # context too old


# ------------------------------------------------------------------ translations
def test_translation_mentions():
    p = Parser()
    out = p.parse(tokenize("read it with me in the King James"), Context())
    assert [(o.code) for o in out if isinstance(o, TranslationMention)] == ["KJV"]
    assert not [o for o in p.parse(tokenize("a web of lies"), Context()) if isinstance(o, TranslationMention)]
    assert [o.code for o in p.parse(tokenize("in the message translation"), Context()) if isinstance(o, TranslationMention)] == ["MSG"]


# ------------------------------------------------------------------ streaming detector
def stream(*updates, **kw):
    d = ReferenceDetector(chapter_len=CHAPTER_LEN, **kw)
    out = []
    for i, (kind, text, *eos) in enumerate(updates):
        out += [(i, e) for e in d.update(text, kind, float(i), end_of_speech=bool(eos))]
    return out


@needs_bible
def test_waits_for_reference_to_finish():
    out = stream(("partial", "turn to John 3."), ("partial", "turn to John 3:16 for God"))
    assert [(i, e.ref, e.mode) for i, e in out] == [(1, "JHN.3.16", "auto")]


@needs_bible
def test_stable_partial_fires_without_next_word():
    out = stream(("partial", "turn to John 3:16."), ("partial", "turn to John 3:16."))
    assert [(i, e.ref) for i, e in out] == [(1, "JHN.3.16")]


@needs_bible
def test_end_of_speech_closes():
    out = stream(("final", "turn to Psalm 23", True))
    assert [(e.ref, e.mode) for _, e in out] == [("PSA.23", "queue")]  # whole chapter: never auto


@needs_bible
def test_no_duplicates_when_partial_becomes_final():
    out = stream(
        ("partial", "John 3:16 for God"),
        ("final", "John 3:16"), ("partial", "for God so loved"),
        ("final", "for God so loved"),
    )
    assert [e.ref for _, e in out] == ["JHN.3.16"]


@needs_bible
def test_partial_revised_by_final():
    out = stream(("partial", "John 3:16 to"), ("partial", "John 3:16 for"), ("final", "John 3:17 for"))
    assert [(e.ref, e.meta.get("replaces")) for _, e in out] == [("JHN.3.16", None), ("JHN.3.17", "JHN.3.16")]


@needs_bible
def test_context_and_translation_flow():
    out = stream(
        ("final", "Now go with me to Romans chapter 8 verse 28."),
        ("final", "Look at verse 31 of that same chapter."),
        ("final", "Read it with me in the King James. Amen."),
    )
    got = [(e.ref, e.mode, e.translation, e.meta.get("replaces")) for _, e in out]
    assert got == [
        ("ROM.8.28", "auto", None, None),
        ("ROM.8.31", "queue", None, None),
        ("ROM.8.31", "queue", "KJV", "ROM.8.31"),
    ]


@needs_bible
def test_old_verse_mentions_not_reread_with_new_context():
    out = stream(("final", "we sang verse 5 of the hymn and now"), ("final", "turn to John 3:16 today"))
    assert [e.ref for _, e in out] == ["JHN.3.16"]


@needs_bible
def test_benchmark_interface():
    d = ReferenceDetector(chapter_len=CHAPTER_LEN)
    evs = d.feed(TranscriptSegment(0, 2.0, "turn to Hebrews 11:1.", end_of_speech=True))
    assert [(e.ref, e.t) for e in evs] == [("HEB.11.1", 2.0)]


@needs_bible
def test_window_trim_does_not_repeat_old_references():
    d = ReferenceDetector(chapter_len=CHAPTER_LEN)
    out = d.update("Let us open our Bibles to the book of Isaiah chapter 53 verse 5.", "final", 1.0, end_of_speech=True)
    for i in range(40):  # lots of speech afterwards pushes the start out of the window
        out += d.update("and he was wounded for our transgressions, he was bruised.", "final", 20.0 + i, end_of_speech=True)
    assert [e.ref for e in out] == ["ISA.53.5"]


@needs_bible
def test_range_extends_settled_verse():
    out = stream(("final", "Psalm 91 from verse 1"), ("final", "to verse 4. He that dwelleth", True))
    assert [(e.ref, e.meta.get("replaces")) for _, e in out][-1] == ("PSA.91.1-4", "PSA.91.1") or [e.ref for _, e in out] == ["PSA.91.1-4"]
