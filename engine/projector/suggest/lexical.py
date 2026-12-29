"""Word-overlap search over verses (BM25), in several translations at once.

Catches what meaning vectors can miss (rare names and exact phrases, a verse read word
for word, archaic KJV wording) and works with no model at all.
"""

from __future__ import annotations

import math
import re
from collections import defaultdict

from projector.bible.books import BOOKS

_WORD = re.compile(r"[a-z]+")
STOP = set("""a about above after again against all am an and any are as at be because been before being below between both but by can
could did do does doing down during each few for from further had has have having he her here hers herself him himself his how i if in
into is it its itself just me more most my myself no nor not now of off on once only or other our ours ourselves out over own same she
should so some such than that the their theirs them themselves then there these they this those through to too under until up upon very
was we were what when where which while who whom why will with would you your yours yourself yourselves unto thee thou thy thine ye hath
shall saith also even let us said one every like may yea o oh lo behold""".split())


def content_words(text: str) -> list[str]:
    return [w for w in _WORD.findall(text.lower()) if w not in STOP and len(w) > 2]


class Lexical:
    def __init__(self, store, translations: list[str], k1: float = 1.2, b: float = 0.75) -> None:
        self.docs: list[tuple[str, int, int]] = []
        self.words: list[set[str]] = []
        tf: list[dict[str, int]] = []
        index: dict[tuple[str, int, int], int] = {}
        for code in translations:
            if not store.has(code):
                continue
            tr = store._tr(code)
            for bk in BOOKS:
                for c, verses in enumerate(tr.books[bk.index], start=1):
                    for v, text in enumerate(verses, start=1):
                        if not text:
                            continue
                        key = (bk.code, c, v)
                        ws = content_words(text)
                        if key in index:  # same verse in another translation: merge the words
                            i = index[key]
                            for w in ws:
                                tf[i][w] = max(tf[i].get(w, 0), ws.count(w))
                            self.words[i] |= set(ws)
                            continue
                        index[key] = len(self.docs)
                        self.docs.append(key)
                        counts: dict[str, int] = defaultdict(int)
                        for w in ws:
                            counts[w] += 1
                        tf.append(dict(counts))
                        self.words.append(set(ws))
        self.index = index
        n = len(self.docs) or 1
        lengths = [sum(t.values()) for t in tf]
        avg = sum(lengths) / n if lengths else 1
        df: dict[str, int] = defaultdict(int)
        for t in tf:
            for w in t:
                df[w] += 1
        self.idf = {w: math.log(1 + (n - d + 0.5) / (d + 0.5)) for w, d in df.items()}
        self.post: dict[str, list[tuple[int, float]]] = defaultdict(list)
        for i, t in enumerate(tf):
            norm = k1 * (1 - b + b * lengths[i] / avg)
            for w, f in t.items():
                self.post[w].append((i, self.idf[w] * f * (k1 + 1) / (f + norm)))

    def search(self, text: str, k: int = 10) -> list[tuple[tuple[str, int, int], float]]:
        scores: dict[int, float] = defaultdict(float)
        for w in set(content_words(text)):
            for i, s in self.post.get(w, ()):
                scores[i] += s
        top = sorted(scores.items(), key=lambda x: -x[1])[:k]
        return [(self.docs[i], s) for i, s in top]

    def score(self, text: str, key: tuple[str, int, int]) -> float:
        i = self.index.get(key)
        if i is None:
            return 0.0
        q = set(content_words(text))
        return sum(self.idf.get(w, 0) for w in q & self.words[i])

    def read_fraction(self, text: str, key: tuple[str, int, int]) -> float:
        """Share of the verse's words that were just said: ~1.0 means it is being read aloud."""
        i = self.index.get(key)
        if i is None or not self.words[i]:
            return 0.0
        return len(set(content_words(text)) & self.words[i]) / len(self.words[i])
