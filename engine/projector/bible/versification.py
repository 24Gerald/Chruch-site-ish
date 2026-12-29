"""Versification: the same passage can have different numbers in different Bibles.

The engine's canonical numbering is the English (KJV-tradition) scheme, which all
the English translations we plan to ship follow almost exactly. Each pack names
its scheme in ``pack.json``. A scheme is a list of rules mapping *its* numbers to
canonical numbers; anything not covered maps to itself.

Built in:

* ``english``  - identity.
* ``hebrew``   - Masoretic numbering used by Jewish and some Catholic and
  non-English Bibles. The main chapter-boundary differences are listed (Joel,
  Malachi, Daniel, ...); check against a real pack before relying on it; Psalm titles counted as verse 1 are handled by
  ``psalm_title_offset``. Extend the table when a pack that needs it arrives.

Small differences *inside* the English family (e.g. 3 John has 14 verses in the
KJV but 15 in the WEB and BSB) don't change any number that exists in both, so
they are handled as missing / extra verses at lookup time, not here.
"""

from __future__ import annotations

from dataclasses import dataclass

# (book, from_chapter, from_v1, from_v2, to_chapter, to_v1)  - verses from_v1..from_v2 shift as a block.
Rule = tuple[str, int, int, int, int, int]

_HEBREW_RULES: list[Rule] = [
    ("GEN", 32, 1, 1, 31, 55),
    ("GEN", 32, 2, 33, 32, 1),
    ("EXO", 21, 37, 37, 22, 1),
    ("EXO", 22, 1, 30, 22, 2),
    ("LEV", 5, 20, 26, 6, 1),
    ("LEV", 6, 1, 23, 6, 8),
    ("NUM", 17, 1, 15, 16, 36),
    ("NUM", 17, 16, 28, 17, 1),
    ("DEU", 13, 1, 1, 12, 32),
    ("DEU", 13, 2, 19, 13, 1),
    ("1SA", 24, 1, 1, 23, 29),
    ("1SA", 24, 2, 23, 24, 1),
    ("2SA", 19, 1, 1, 18, 33),
    ("2SA", 19, 2, 44, 19, 1),
    ("1KI", 5, 1, 14, 4, 21),
    ("1KI", 5, 15, 32, 5, 1),
    ("2KI", 12, 1, 1, 11, 21),
    ("2KI", 12, 2, 22, 12, 1),
    ("1CH", 5, 27, 41, 6, 1),
    ("1CH", 6, 1, 66, 6, 16),
    ("2CH", 1, 18, 18, 2, 1),
    ("2CH", 2, 1, 17, 2, 2),
    ("NEH", 3, 33, 38, 4, 1),
    ("NEH", 4, 1, 17, 4, 7),
    ("JOB", 40, 25, 32, 41, 1),
    ("JOB", 41, 1, 26, 41, 9),
    ("ECC", 4, 17, 17, 5, 1),
    ("ECC", 5, 1, 19, 5, 2),
    ("SNG", 7, 1, 1, 6, 13),
    ("SNG", 7, 2, 14, 7, 1),
    ("ISA", 8, 23, 23, 9, 1),
    ("ISA", 9, 1, 20, 9, 2),
    ("JER", 8, 23, 23, 9, 1),
    ("JER", 9, 1, 25, 9, 2),
    ("DAN", 3, 31, 33, 4, 1),
    ("DAN", 4, 1, 34, 4, 4),
    ("DAN", 6, 1, 1, 5, 31),
    ("DAN", 6, 2, 29, 6, 1),
    ("EZK", 21, 1, 5, 20, 45),
    ("EZK", 21, 6, 37, 21, 1),
    ("HOS", 2, 1, 2, 1, 10),
    ("HOS", 2, 3, 25, 2, 1),
    ("HOS", 12, 1, 1, 11, 12),
    ("HOS", 12, 2, 15, 12, 1),
    ("HOS", 14, 1, 1, 13, 16),
    ("HOS", 14, 2, 10, 14, 1),
    ("JOL", 3, 1, 5, 2, 28),
    ("JOL", 4, 1, 21, 3, 1),
    ("JON", 2, 1, 1, 1, 17),
    ("JON", 2, 2, 11, 2, 1),
    ("MIC", 4, 14, 14, 5, 1),
    ("MIC", 5, 1, 14, 5, 2),
    ("NAM", 2, 1, 1, 1, 15),
    ("NAM", 2, 2, 14, 2, 1),
    ("ZEC", 2, 1, 4, 1, 18),
    ("ZEC", 2, 5, 17, 2, 1),
    ("MAL", 3, 19, 24, 4, 1),
]

# Psalms whose title is verse 1 in Hebrew numbering (so Hebrew v.N = English v.N-1).
# Partial list of the common ones; Psalms with two-verse titles (51, 52, 54, 60) shift by 2.
_HEBREW_PSALM_TITLE = {
    3: 1, 4: 1, 5: 1, 6: 1, 7: 1, 8: 1, 9: 1, 12: 1, 13: 1, 18: 1, 19: 1, 20: 1, 21: 1, 22: 1,
    30: 1, 31: 1, 34: 1, 36: 1, 38: 1, 39: 1, 40: 1, 41: 1, 42: 1, 44: 1, 45: 1, 46: 1, 47: 1,
    48: 1, 49: 1, 51: 2, 52: 2, 53: 1, 54: 2, 55: 1, 56: 1, 57: 1, 58: 1, 59: 1, 60: 2, 61: 1,
    62: 1, 63: 1, 64: 1, 65: 1, 67: 1, 68: 1, 69: 1, 70: 1, 75: 1, 76: 1, 77: 1, 80: 1, 81: 1,
    83: 1, 84: 1, 85: 1, 88: 1, 89: 1, 92: 1, 102: 1, 108: 1, 140: 1, 142: 1,
}


@dataclass(frozen=True)
class Scheme:
    name: str
    rules: tuple[Rule, ...] = ()
    psalm_title_offset: dict[int, int] | None = None

    def to_canonical(self, book: str, chapter: int, verse: int) -> tuple[int, int]:
        """Map a (chapter, verse) in this scheme to canonical (chapter, verse)."""
        for b, fc, f1, f2, tc, t1 in self.rules:
            if b == book and fc == chapter and f1 <= verse <= f2:
                return tc, t1 + (verse - f1)
        if book == "PSA" and self.psalm_title_offset:
            off = self.psalm_title_offset.get(chapter, 0)
            if off:
                return chapter, max(verse - off, 0)  # 0 = the title itself
        return chapter, verse

    def from_canonical(self, book: str, chapter: int, verse: int) -> tuple[int, int]:
        """Inverse of ``to_canonical``."""
        for b, fc, f1, f2, tc, t1 in self.rules:
            if b == book and tc == chapter and t1 <= verse <= t1 + (f2 - f1):
                return fc, f1 + (verse - t1)
        if book == "PSA" and self.psalm_title_offset:
            off = self.psalm_title_offset.get(chapter, 0)
            if off:
                return chapter, verse + off
        return chapter, verse


SCHEMES: dict[str, Scheme] = {
    "english": Scheme("english"),
    "hebrew": Scheme("hebrew", tuple(_HEBREW_RULES), _HEBREW_PSALM_TITLE),
}


def scheme(name: str) -> Scheme:
    try:
        return SCHEMES[name]
    except KeyError:
        raise KeyError(f"unknown versification {name!r}; known: {sorted(SCHEMES)}") from None
