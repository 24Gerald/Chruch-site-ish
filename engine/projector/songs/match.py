"""Fuzzy matching of heard words against song lyrics.

Speech recognition on singing is rough: words are dropped, merged and misheard ("wretch"
-> "wrench", "'twas" -> "was"). So lines are compared with a local alignment
(Smith-Waterman) over words, where two words count as the same if they are spelled
nearly the same, and rare words count for more than common ones ("the", "Lord", "Jesus").
"""

from __future__ import annotations

import difflib
import math
import re
from collections import defaultdict
from dataclasses import dataclass
from functools import lru_cache

_WORD = re.compile(r"[a-z0-9']+")
_FOLD = {"'twas": "twas", "'tis": "tis", "o'er": "oer", "e'en": "even", "ev'ry": "every", "heav'n": "heaven", "pow'r": "power"}


def tokens(text: str) -> list[str]:
    out = []
    for w in _WORD.findall(text.lower().replace("’", "'")):
        w = _FOLD.get(w, w).strip("'")
        if w:
            out.append(w)
    return out


@lru_cache(maxsize=200_000)
def word_sim(a: str, b: str) -> float:
    if a == b:
        return 1.0
    if abs(len(a) - len(b)) > 3 or min(len(a), len(b)) < 3:
        return 0.0
    r = difflib.SequenceMatcher(None, a, b).ratio()
    return r if r >= 0.75 else 0.0


@dataclass
class Alignment:
    score: float
    matched: float  # weighted matched words
    q_start: int
    q_end: int  # index after the last aligned query word
    l_start: int
    l_end: int  # index after the last aligned line word


def align(q: list[str], l: list[str], weight=lambda w: 1.0) -> Alignment:
    """Best local alignment of query words ``q`` against line words ``l``."""
    if not q or not l:
        return Alignment(0, 0, 0, 0, 0, 0)
    n, m = len(q), len(l)
    H = [[0.0] * (m + 1) for _ in range(n + 1)]
    M = [[0.0] * (m + 1) for _ in range(n + 1)]
    S = [[(0, 0)] * (m + 1) for _ in range(n + 1)]  # start of the alignment ending here
    best = (0.0, 0, 0)
    for i in range(1, n + 1):
        wq = weight(q[i - 1])
        for j in range(1, m + 1):
            sim = word_sim(q[i - 1], l[j - 1])
            diag = H[i - 1][j - 1] + (sim * wq if sim else -0.5 * wq)
            up = H[i - 1][j] - 0.4
            left = H[i][j - 1] - 0.4
            h = max(0.0, diag, up, left)
            H[i][j] = h
            if h == 0.0:
                M[i][j], S[i][j] = 0.0, (i, j)
            elif h == diag:
                M[i][j] = M[i - 1][j - 1] + (sim * wq if sim else 0.0)
                S[i][j] = S[i - 1][j - 1] if H[i - 1][j - 1] > 0 else (i - 1, j - 1)
            elif h == up:
                M[i][j], S[i][j] = M[i - 1][j], S[i - 1][j]
            else:
                M[i][j], S[i][j] = M[i][j - 1], S[i][j - 1]
            if h > best[0]:
                best = (h, i, j)
    h, i, j = best
    if h <= 0:
        return Alignment(0, 0, 0, 0, 0, 0)
    si, sj = S[i][j]
    return Alignment(h, M[i][j], si, i, sj, j)


@dataclass
class LineRef:
    song: str
    line: int  # 1-based line number in the song (each section counted once)
    words: list[str]


class LyricIndex:
    """Every song line in the library, with word weights (rare words matter more)."""

    def __init__(self, songs) -> None:
        self.lines: list[LineRef] = []
        df: dict[str, int] = defaultdict(int)
        for s in songs:
            for n, _sid, text in s.numbered_lines():
                ws = tokens(text)
                if ws:
                    self.lines.append(LineRef(s.id, n, ws))
                    for w in set(ws):
                        df[w] += 1
        total = max(1, len(self.lines))
        # weight in (0.25, 1]: words in nearly every line count a quarter of a rare word
        self.idf = {w: max(0.25, min(1.0, math.log(total / c) / math.log(max(total, 3)))) for w, c in df.items()}
        self.by_word: dict[str, list[int]] = defaultdict(list)
        self.by_prefix: dict[str, list[int]] = defaultdict(list)
        for k, lr in enumerate(self.lines):
            for w in set(lr.words):
                self.by_word[w].append(k)
                if len(w) >= 4:
                    self.by_prefix[w[:4]].append(k)

    def weight(self, w: str) -> float:
        return self.idf.get(w, 1.0)

    def candidates(self, q: list[str], limit: int = 300) -> list[int]:
        """Lines sharing a meaningful word (or its first 4 letters) with the query."""
        score: dict[int, float] = defaultdict(float)
        for w in set(q):
            wt = self.weight(w)
            if wt < 0.3:
                continue
            for k in self.by_word.get(w, ()):
                score[k] += wt
            if len(w) >= 4:
                for k in self.by_prefix.get(w[:4], ()):
                    score[k] += 0.5 * wt
        return sorted(score, key=score.get, reverse=True)[:limit]  # type: ignore[arg-type]

    def coverage(self, q: list[str], line: list[str]) -> tuple[float, Alignment]:
        """How much of ``line`` the query covers (0..1, weighted by word rarity)."""
        a = align(q, line, self.weight)
        total = sum(self.weight(w) for w in line) or 1.0
        return min(1.0, a.matched / total), a
