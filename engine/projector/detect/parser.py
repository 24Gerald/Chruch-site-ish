"""Find scripture references in tokens.

Recognised forms (digits or number words, any mix):

    John 3:16 / John 3.16 / John 3-16     Whisper writes all three for "three sixteen"
    John three sixteen / Romans 8 28        two bare numbers after a book
    Romans chapter 8 verse 28 / Romans 8, verse 28
    1 Corinthians 13:4-7 / 13-4-7 / thirteen four through seven / verses 4 to 7 / 16 and 17
    Psalm 91 from verse 1 to verse 4
    Psalm 23                                 whole chapter
    Jude 3 / Jude 1:3                        single-chapter books: the number is the verse
    verse 31 [of that same chapter]          uses the current book and chapter
    chapter 9 [verse 2]                      uses the current book
    verse 28 of Romans 8                     book after the verse
    the next verse                           current verse + 1
    ... in the King James / read it in KJV   translation call (attached by the detector)

The parser is pure: it returns candidates with a confidence and the reasons for
it; the detector decides when a candidate is stable enough to act on.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Callable

from projector.bible.aliases import AMBIGUOUS_WORDS, match_book, match_translation
from projector.bible.books import BY_CODE
from projector.bible.refs import Ref
from projector.detect.tokens import Token, parse_number

ChapterLen = Callable[[str, int], int]  # (book, chapter) -> number of verses, 0 if unknown

RANGE_WORDS = {"to", "through", "thru", "till", "until", "and"}
VERSE_WORDS = {"verse", "verses", "v", "vs", "vv"}
CUE_WORDS = {
    "turn", "open", "read", "reading", "look", "go", "says", "saith", "said", "text", "scripture",
    "found", "written", "according", "bible", "bibles", "passage", "find",
}
# Short translation names that are also everyday words need "in the / from the / the" before them.
_WEAK_TRANSLATIONS = {"web", "message", "passion", "amplified", "amp", "msg", "the message", "the passion", "the amplified"}
_TRANSLATION_CUES = {"the", "in", "from", "version", "translation"}

CONF_EXPLICIT = 0.9  # book + chapter + verse with a separator or the word "verse"
CONF_BARE = 0.85  # book + two bare numbers ("John three sixteen")
CONF_CHAPTER = 0.6  # book + chapter only
CONF_CONTEXT = 0.75  # "verse 31" using the current chapter
CONF_NEXT = 0.65  # "the next verse"
AUTO_THRESHOLD = 0.85


@dataclass
class Context:
    """What the preacher is "in" right now, for references that leave things out."""

    book: str | None = None
    chapter: int | None = None
    verse: int | None = None
    translation: str | None = None
    t: float = -1e9  # stream time of the last explicit reference


@dataclass
class Candidate:
    start: int  # token index
    end: int  # token index after the last token used
    ref: Ref
    form: str  # explicit | bare | chapter | context | next
    confidence: float
    reasons: list[str] = field(default_factory=list)

    @property
    def has_verse(self) -> bool:
        return self.ref.verse is not None


@dataclass
class TranslationMention:
    start: int
    end: int
    code: str


def _numberish(toks: list[Token], i: int) -> bool:
    return parse_number(toks, i) is not None


def _is_book_start(texts: list[str], toks: list[Token], i: int) -> bool:
    """A number that starts "1 John" belongs to the next reference, not this one."""
    m = match_book(texts, i)
    return bool(m and m[1] > 1 and _numberish(toks, i + m[1]))


class Parser:
    def __init__(self, chapter_len: ChapterLen | None = None, context_ttl_s: float = 600.0) -> None:
        self.chapter_len = chapter_len or (lambda b, c: 0)
        self.context_ttl_s = context_ttl_s

    # ------------------------------------------------------------ helpers
    def _num(self, toks: list[Token], i: int) -> tuple[int, int] | None:
        return parse_number(toks, i)

    def _range_end(self, toks: list[Token], texts: list[str], j: int, v: int) -> tuple[int | None, int | None, int]:
        """After verse ``v`` at ``j``: optional "-7" / "to 7" / "and 17" / "to 4:2". Returns (end_chapter, end_verse, j)."""
        if j < len(toks) and (toks[j].kind == "dash" or texts[j] in RANGE_WORDS):
            k = j + 1
            if k < len(toks) and texts[k] in VERSE_WORDS:  # "verse 1 to verse 4"
                k += 1
            if _is_book_start(texts, toks, k):
                return None, None, j
            n = self._num(toks, k)
            if n:
                w, k2 = n
                if k2 + 1 < len(toks) and toks[k2].kind == "colon" and toks[k2 + 1].kind == "num":
                    return w, toks[k2 + 1].value, k2 + 2  # "16 to 4:2" across chapters
                if w > v and (texts[j] != "and" or w <= v + 3):  # "16 and 17", not "16 and 40"
                    return None, w, k2
        return None, None, j

    def _verse_after(self, toks: list[Token], texts: list[str], j: int, allow_bare: bool) -> tuple[int, int, str] | None:
        """Verse number following a chapter at ``j``. Returns (verse, j, form)."""
        if j >= len(toks):
            return None
        if (toks[j].kind in ("colon", "dash") or texts[j] in ("colon", "colons")) and j + 1 < len(toks):
            n = self._num(toks, j + 1)
            if n:
                return n[0], n[1], "explicit"
        k = j + 1 if texts[j] == "from" else j  # "Psalm 91 from verse 1"
        if k < len(toks) and texts[k] in VERSE_WORDS:
            n = self._num(toks, k + 1)
            if n:
                return n[0], n[1], "explicit"
        if allow_bare and not _is_book_start(texts, toks, j):
            n = self._num(toks, j)
            if n:
                return n[0], n[1], "bare"
        return None

    def _check(self, book: str, c: int, v: int | None, ec: int | None, ev: int | None, reasons: list[str]) -> tuple[Ref, float] | None:
        b = BY_CODE[book]
        if not 1 <= c <= b.chapters:
            return None
        penalty = 0.0
        n = self.chapter_len(book, c)
        if v is not None and n:
            if v > n:
                reasons.append(f"{b.name} {c} has {n} verses, not {v}")
                return Ref(book, c), -0.2
            if ev is not None and ec is None and ev > n:
                reasons.append("range end past end of chapter; trimmed")
                ev, penalty = n, 0.1
        if ec is not None and not (c < ec <= b.chapters):
            ec, ev = None, None
        if ev is not None and ec is None and v is not None and ev <= v:
            ev = None
        try:
            return Ref(book, c, v, ec, ev), -penalty
        except ValueError:
            return None

    def _cue(self, texts: list[str], i: int) -> bool:
        return any(w in CUE_WORDS for w in texts[max(0, i - 8) : i])

    # ------------------------------------------------------------ main
    def parse(self, toks: list[Token], ctx: Context, now: float = 0.0) -> list[Candidate | TranslationMention]:
        texts = [t.text for t in toks]
        out: list[Candidate | TranslationMention] = []
        ctx_ok = ctx.book is not None and now - ctx.t <= self.context_ttl_s
        i = 0
        while i < len(toks):
            # --- translation call
            tm = match_translation(texts, i)
            if tm:
                code, n = tm
                name = " ".join(texts[i : i + n])
                if name not in _WEAK_TRANSLATIONS or (i > 0 and texts[i - 1] in _TRANSLATION_CUES):
                    out.append(TranslationMention(i, i + n, code))
                    i += n
                    continue

            # --- book + numbers
            m = match_book(texts, i) if toks[i].kind in ("word", "num") else None
            if m:
                code, n = m
                j = i + n
                if j < len(toks) and texts[j] == "chapter":
                    j += 1
                cand = self._after_book(toks, texts, i, j, code)
                if cand:
                    out.append(cand)
                    i = cand.end
                    continue
                i += n
                continue

            # --- "verse 31 [of that same chapter | of Romans 8 | of chapter 8]"
            if texts[i] in VERSE_WORDS and _numberish(toks, i + 1):
                v, j = self._num(toks, i + 1)  # type: ignore[misc]
                ec, ev, j = self._range_end(toks, texts, j, v)
                cand = self._verse_of(toks, texts, i, j, v, ec, ev, ctx, ctx_ok)
                if cand:
                    out.append(cand)
                    i = cand.end
                    continue

            # --- "chapter 9 [verse 2]" in the current book
            if texts[i] == "chapter" and ctx_ok and _numberish(toks, i + 1):
                c, j = self._num(toks, i + 1)  # type: ignore[misc]
                va = self._verse_after(toks, texts, j, allow_bare=False)
                v, ev = (va[0], None) if va else (None, None)
                if va:
                    j = va[1]
                    _, ev, j = self._range_end(toks, texts, j, v)
                reasons = ["book from context"]
                chk = self._check(ctx.book, c, v, None, ev, reasons)  # type: ignore[arg-type]
                if chk:
                    ref, pen = chk
                    base = CONF_CONTEXT if ref.verse else CONF_CHAPTER - 0.1
                    out.append(Candidate(i, j, ref, "context", base + pen + (0.05 if self._cue(texts, i) else 0), reasons))
                    i = j
                    continue

            # --- "the next verse" / "the following verse"
            if texts[i] in ("next", "following") and i + 1 < len(toks) and texts[i + 1] == "verse" and ctx_ok and ctx.verse:
                chk = self._check(ctx.book, ctx.chapter, ctx.verse + 1, None, None, ["next verse"])  # type: ignore[arg-type]
                if chk and chk[0].verse:
                    out.append(Candidate(i, i + 2, chk[0], "next", CONF_NEXT, ["next verse"]))
                    i += 2
                    continue
            i += 1
        return out

    def _after_book(self, toks: list[Token], texts: list[str], i: int, j: int, code: str) -> Candidate | None:
        book = BY_CODE[code]
        if book.single_chapter and j < len(toks) and texts[j] in VERSE_WORDS:
            j += 1  # "Philemon verse 6"
        num = self._num(toks, j)
        if not num:
            return None
        reasons: list[str] = []
        first, j = num
        if book.single_chapter:
            c, v, form = 1, first, "explicit"
            va = self._verse_after(toks, texts, j, allow_bare=False)
            if first == 1 and va:  # "Jude 1:3" / "Jude chapter 1 verse 3"
                v, j, form = va
            reasons.append("single-chapter book: number is the verse")
        else:
            c = first
            va = self._verse_after(toks, texts, j, allow_bare=True)
            if va:
                v, j, form = va
            else:
                v, form = None, "chapter"
        ec = ev = None
        if v is not None:
            ec, ev, j = self._range_end(toks, texts, j, v)
            # Whisper's "13-4-7": chapter 13, verses 4-7 (already handled as dash + range)
        chk = self._check(code, c, v, ec, ev, reasons)
        if not chk:
            return None
        ref, pen = chk
        base = {"explicit": CONF_EXPLICIT, "bare": CONF_BARE}.get(form, CONF_CHAPTER) if ref.verse else CONF_CHAPTER
        if ref.verse is None and v is not None:
            base = CONF_CHAPTER + pen  # verse didn't exist: fall back to the chapter, low confidence
            pen = 0.0
        name = texts[i]
        if name in AMBIGUOUS_WORDS and match_book(texts, i)[1] == 1:  # type: ignore[index]
            pen -= 0.05 if ref.verse else 0.2
            reasons.append(f"'{name}' is also an ordinary word / name")
        if self._cue(texts, i):
            pen += 0.05
            reasons.append("cue word before it")
        return Candidate(i, j, ref, form if ref.verse else "chapter", round(min(0.98, base + pen), 3), reasons)

    def _verse_of(self, toks, texts, i, j, v, ec, ev, ctx: Context, ctx_ok: bool) -> Candidate | None:
        reasons: list[str] = []
        book, chapter = (ctx.book, ctx.chapter) if ctx_ok else (None, None)
        form = "context"
        if j < len(toks) and texts[j] == "of":
            k = j + 1
            while k < len(toks) and texts[k] in ("that", "the", "same", "this"):
                k += 1
            if k < len(toks) and texts[k] == "chapter":
                k += 1
                n = self._num(toks, k)
                if n and book:
                    chapter, k = n
                j = k
            else:
                m = match_book(texts, k)
                if m and _numberish(toks, k + m[1]):
                    book = m[0]
                    k2 = k + m[1]
                    if k2 < len(toks) and texts[k2] == "chapter":
                        k2 += 1
                    chapter, k2 = self._num(toks, k2)  # type: ignore[misc]
                    j, form = k2, "explicit"
                    reasons.append("book named after the verse")
                elif k > j + 1:  # "of that same chapter"
                    j = k
        if not book or not chapter:
            return None
        if form == "context":
            reasons.append("book and chapter from context")
        chk = self._check(book, chapter, v, ec, ev, reasons)
        if not chk or chk[0].verse is None:
            return None
        ref, pen = chk
        base = CONF_EXPLICIT if form == "explicit" else CONF_CONTEXT
        return Candidate(i, j, ref, form, round(base + pen + (0.05 if self._cue(texts, i) else 0), 3), reasons)
