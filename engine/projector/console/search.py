"""Manual search for the operator: typed references in any form, or words from the verse.

    "jn 3 16", "John 3:16-18", "1 cor 13", "ps 23"     -> references (validated)
    "God so loved", "shepherd want"                     -> verses containing all the words,
                                                           exact phrase matches first
"""

from __future__ import annotations

import re
from collections import defaultdict

from projector.bible.books import BOOKS
from projector.bible.store import BibleStore
from projector.detect.parser import Candidate, Context, Parser
from projector.detect.tokens import tokenize

_WORD = re.compile(r"[a-z0-9']+")


def _words(text: str) -> list[str]:
    return [w.strip("'") for w in _WORD.findall(text.lower().replace("’", "'")) if w.strip("'")]


class VerseIndex:
    """Word -> verses, for one translation. Built on first use (~0.5 s for a full Bible)."""

    def __init__(self, store: BibleStore, code: str) -> None:
        self.code = code
        self.verses: list[tuple[str, int, int, str]] = []
        self.index: dict[str, set[int]] = defaultdict(set)
        tr = store._tr(code)
        for b in BOOKS:
            for c, verses in enumerate(tr.books[b.index], start=1):
                for v, text in enumerate(verses, start=1):
                    if not text:
                        continue
                    i = len(self.verses)
                    self.verses.append((b.code, c, v, text))
                    for w in set(_words(text)):
                        self.index[w].add(i)

    def search(self, query: str, limit: int = 20) -> list[tuple[str, int, int, str]]:
        terms = _words(query)
        if not terms:
            return []
        sets = sorted((self.index.get(t, set()) for t in terms), key=len)
        hits = set.intersection(*sets) if sets else set()
        phrase = " ".join(terms)

        def rank(i: int) -> tuple[int, int, int]:
            text = " ".join(_words(self.verses[i][3]))
            return (0 if phrase in text else 1, len(text), i)

        return [self.verses[i] for i in sorted(hits, key=rank)[:limit]]


class Searcher:
    def __init__(self, store: BibleStore) -> None:
        self.store = store
        self.parser = Parser(lambda b, c: store.chapter_length(b, c))
        self._indexes: dict[str, VerseIndex] = {}

    def index(self, code: str) -> VerseIndex:
        if code not in self._indexes:
            self._indexes[code] = VerseIndex(self.store, code)
        return self._indexes[code]

    def search(self, query: str, translation: str | None = None, limit: int = 20) -> dict:
        code, _ = self.store.resolve(translation)
        refs = []
        for cand in self.parser.parse(tokenize(query), Context(), now=0.0):
            if isinstance(cand, Candidate):
                p = self.store.get(cand.ref, code)
                if p.found:
                    refs.append({"ref": str(cand.ref), "display": cand.ref.display(), "text": p.text[:240]})
        verses = []
        if not refs:
            for b, c, v, text in self.index(code).search(query, limit):
                ref = f"{b}.{c}.{v}"
                verses.append({"ref": ref, "display": f"{next(x.name for x in BOOKS if x.code == b)} {c}:{v}", "text": text})
        return {"query": query, "translation": code, "refs": refs, "verses": verses}
