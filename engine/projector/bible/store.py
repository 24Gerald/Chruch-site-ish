"""In-memory Bible store: every loaded translation, ready for lookups in microseconds.

    bible = BibleStore.load_default()           # every pack under data/bibles (+ data/bibles-licensed)
    p = bible.get("JHN.3.16", "KJV")
    p.text  -> "For God so loved the world, ..."

Storage per translation is ``books[book_index][chapter-1][verse-1] -> str`` with
``""`` for verses the translation doesn't have (e.g. verses some modern texts
leave out, like Matthew 17:21).
"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path

from projector.bible.books import BOOKS, BY_CODE
from projector.bible.pack import PackMeta, find_packs, read_meta, read_verses
from projector.bible.refs import Ref
from projector.bible.versification import scheme

REPO_ROOT = Path(__file__).resolve().parents[3]
DEFAULT_ROOTS = (REPO_ROOT / "data" / "bibles", REPO_ROOT / "data" / "bibles-licensed")


class TranslationUnavailable(KeyError):
    pass


@dataclass
class Passage:
    ref: Ref
    translation: str
    verses: list[tuple[int, int, str]]  # (chapter, verse, text)
    missing: list[str] = field(default_factory=list)  # verses this translation doesn't have
    joined: list[str] = field(default_factory=list)  # verses printed inside the previous verse

    @property
    def text(self) -> str:
        return " ".join(t for _, _, t in self.verses)

    @property
    def found(self) -> bool:
        return bool(self.verses)


class _Translation:
    def __init__(self, meta: PackMeta) -> None:
        self.meta = meta
        self.scheme = scheme(meta.versification)
        self.books: list[list[list[str]]] = [[] for _ in BOOKS]
        self.joined = set(meta.joined_verses)

    def put(self, book: str, chapter: int, verse: int, text: str) -> None:
        chapters = self.books[BY_CODE[book].index]
        while len(chapters) < chapter:
            chapters.append([])
        verses = chapters[chapter - 1]
        while len(verses) < verse:
            verses.append("")
        verses[verse - 1] = text

    def chapter_len(self, book: str, chapter: int) -> int:
        chapters = self.books[BY_CODE[book].index]
        return len(chapters[chapter - 1]) if 0 < chapter <= len(chapters) else 0

    def text(self, book: str, chapter: int, verse: int) -> str:
        chapters = self.books[BY_CODE[book].index]
        if 0 < chapter <= len(chapters):
            verses = chapters[chapter - 1]
            if 0 < verse <= len(verses):
                return verses[verse - 1]
        return ""


class BibleStore:
    def __init__(self) -> None:
        self._t: dict[str, _Translation] = {}
        self.default = "KJV"

    # ------------------------------------------------------------ loading
    def add_pack(self, folder: Path) -> PackMeta:
        meta = read_meta(folder)
        tr = _Translation(meta)
        for b, c, v, text in read_verses(folder):
            tr.put(b, c, v, text)
        self._t[meta.code] = tr
        return meta

    @classmethod
    def load(cls, *roots: Path) -> "BibleStore":
        store = cls()
        for folder in find_packs(*roots):
            store.add_pack(folder)
        if store._t and store.default not in store._t:
            store.default = sorted(store._t)[0]
        return store

    @classmethod
    def load_default(cls) -> "BibleStore":
        return cls.load(*DEFAULT_ROOTS)

    # ------------------------------------------------------------ queries
    @property
    def translations(self) -> list[str]:
        return sorted(self._t)

    def meta(self, code: str) -> PackMeta:
        return self._tr(code).meta

    def has(self, code: str) -> bool:
        return code.upper() in self._t

    def resolve(self, requested: str | None) -> tuple[str, bool]:
        """Translation to use for a request, and whether we had to fall back.

        "Read it in the NIV" when no NIV pack is installed -> (default, True), so the
        console can show "NIV not installed - showing KJV".
        """
        if requested and requested.upper() in self._t:
            return requested.upper(), False
        return self.default, bool(requested)

    def _tr(self, code: str) -> _Translation:
        try:
            return self._t[code.upper()]
        except KeyError:
            raise TranslationUnavailable(f"{code} is not installed; have {self.translations}") from None

    def chapter_length(self, book: str, chapter: int, translation: str | None = None) -> int:
        return self._tr(translation or self.default).chapter_len(book, chapter)

    def exists(self, ref: Ref | str, translation: str | None = None) -> bool:
        ref = Ref.parse(ref) if isinstance(ref, str) else ref
        n = self.chapter_length(ref.book, ref.chapter, translation)
        if ref.verse is None:
            return n > 0
        return ref.verse <= n

    def get(self, ref: Ref | str, translation: str | None = None) -> Passage:
        ref = Ref.parse(ref) if isinstance(ref, str) else ref
        code = (translation or self.default).upper()
        tr = self._tr(code)
        start_v = ref.verse or 1
        end_c = ref.end_chapter or ref.chapter
        if ref.verse is None:
            end_v = tr.chapter_len(ref.book, ref.chapter)
        elif ref.end_verse is None:
            end_v = ref.verse
        else:
            end_v = ref.end_verse
        verses, missing, joined = [], [], []
        for c in range(ref.chapter, end_c + 1):
            n = tr.chapter_len(ref.book, c)
            v0 = start_v if c == ref.chapter else 1
            v1 = end_v if c == end_c else n
            for v in range(v0, v1 + 1):
                key = f"{ref.book}.{c}.{v}"
                t = tr.text(ref.book, c, v)
                if t:
                    verses.append((c, v, t))
                elif key in tr.joined:
                    joined.append(key)
                else:
                    missing.append(key)
        return Passage(ref, code, verses, missing, joined)

    def convert(self, ref: Ref, from_t: str, to_t: str) -> Ref:
        """Same passage in another translation's numbering (only differs across schemes)."""
        a, b = self._tr(from_t).scheme, self._tr(to_t).scheme
        if a.name == b.name or ref.verse is None:
            return ref
        c, v = b.from_canonical(ref.book, *a.to_canonical(ref.book, ref.chapter, ref.verse))
        if ref.end_verse is None:
            return Ref(ref.book, c, v)
        ec, ev = b.from_canonical(ref.book, *a.to_canonical(ref.book, ref.end_chapter or ref.chapter, ref.end_verse))
        return Ref(ref.book, c, v, ec if ec != c else None, ev)

    def compare(self, translation: str, against: str | None = None) -> dict[str, list[str]]:
        """Verses present in one translation but not the other (import sanity check)."""
        a, b = self._tr(translation), self._tr(against or self.default)
        only_a, only_b = [], []
        for bk in BOOKS:
            for c in range(1, bk.chapters + 1):
                na, nb = a.chapter_len(bk.code, c), b.chapter_len(bk.code, c)
                for v in range(1, max(na, nb) + 1):
                    ta, tb = a.text(bk.code, c, v), b.text(bk.code, c, v)
                    if ta and not tb:
                        only_a.append(f"{bk.code}.{c}.{v}")
                    elif tb and not ta and f"{bk.code}.{c}.{v}" not in a.joined:
                        only_b.append(f"{bk.code}.{c}.{v}")
        return {f"only_in_{a.meta.code}": only_a, f"only_in_{b.meta.code}": only_b}
