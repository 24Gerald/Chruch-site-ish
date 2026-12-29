"""Nudging recognition towards Bible vocabulary, and fixing what it still gets wrong.

1. ``bias_prompt()``: text given to Whisper as "previous context". Whisper copies
   the style and vocabulary of its prompt, so a prompt full of book names written
   as "John 3:16" makes it write references that way and spell names right.
2. ``keyterms()``: the list given to Deepgram (and as Whisper hotwords).
3. ``BookNameCorrector``: after recognition, a word that sits right before a
   chapter number and *nearly* matches a book name is replaced by it
   ("Filipians 4:13" -> "Philippians 4:13", "Romance 8 28" -> "Romans 8 28").

Churches add their own words (pastor's name, church name, local terms) with ``extra``.
"""

from __future__ import annotations

import difflib
import re

from projector.bible.aliases import book_aliases, normalize
from projector.bible.books import BOOKS, BY_CODE

_NUM_WORDS = {
    "one", "two", "three", "four", "five", "six", "seven", "eight", "nine", "ten", "eleven", "twelve",
    "thirteen", "fourteen", "fifteen", "sixteen", "seventeen", "eighteen", "nineteen", "twenty",
    "thirty", "forty", "fifty", "sixty", "seventy", "eighty", "ninety", "hundred", "chapter", "verse", "verses",
}


def bias_prompt(extra: list[str] | None = None) -> str:
    """Short (well under Whisper's 224-token prompt limit) scripture-flavoured context."""
    names = ", ".join(b.name for b in BOOKS)
    base = (
        f"Sermon with Bible readings from {names}. "
        "Turn with me to John 3:16, Romans 8:28, Psalm 23:1, 1 Corinthians 13:4-7 and Philippians 4:13. Amen."
    )
    if extra:
        base += " " + ", ".join(extra) + "."
    return base


def keyterms(extra: list[str] | None = None) -> list[str]:
    terms = [b.name for b in BOOKS] + ["Hallelujah", "Amen", "Holy Spirit", "King James"]
    return terms + list(extra or [])


def _is_number(tok: str) -> bool:
    return bool(re.fullmatch(r"\d+([:.]\d+)?(-\d+)?", tok)) or tok.lower() in _NUM_WORDS


# Common words that precede numbers and must never be "corrected" into book names.
_STOP = {
    "at", "about", "around", "page", "number", "verse", "verses", "chapter", "chapters", "and", "to", "of", "in",
    "is", "was", "the", "for", "by", "from", "till", "until", "all", "only", "over", "under", "give", "gave",
    "take", "took", "said", "says", "turn", "read", "see", "look", "times", "people", "years", "days", "men",
    "women", "children", "point", "step", "part", "room", "seat", "row", "psalms", "minutes", "hours",
}


class BookNameCorrector:
    def __init__(self, threshold: float = 0.8, extra_known: set[str] | None = None) -> None:
        self.threshold = threshold
        # single-word book names (multi-word ones are rarely misheard as one word)
        self.names = sorted({a for a in book_aliases() if " " not in a and not a[0].isdigit() and len(a) >= 4})
        self.known = set(book_aliases()) | (extra_known or set())

    def best(self, word: str) -> str | None:
        w = normalize(word)
        if len(w) < 3 or w in self.known or w in _STOP:
            return None
        cands = difflib.get_close_matches(w, self.names, n=1, cutoff=self.threshold)
        if not cands:
            return None
        return BY_CODE[book_aliases()[cands[0]]].name  # official spelling, not the misspelled alias

    def correct(self, text: str) -> tuple[str, list[tuple[str, str]]]:
        """Return corrected text and the (from, to) replacements made."""
        toks = text.split()
        fixes = []
        for i, tok in enumerate(toks[:-1]):
            nxt = toks[i + 1].strip(",.;")
            if not _is_number(nxt):
                continue
            core = tok.strip(",.;:!?\"'")
            fix = self.best(core)
            if fix:
                toks[i] = tok.replace(core, fix)
                fixes.append((core, fix))
        return " ".join(toks), fixes
