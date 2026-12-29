"""Canonical scripture references.

String form (also used in events and the corpus)::

    JHN.3          whole chapter
    JHN.3.16       one verse
    JHN.3.16-18    verse range in one chapter
    ROM.8.38-9.2   range across chapters
"""

from __future__ import annotations

import re
from dataclasses import dataclass

from projector.bible.books import BY_CODE, book

_RE = re.compile(r"^([1-3]?[A-Z]{2,3})\.(\d+)(?:\.(\d+)(?:-(?:(\d+)\.)?(\d+))?)?$")


@dataclass(frozen=True, order=True)
class Ref:
    book: str
    chapter: int
    verse: int | None = None  # None = whole chapter
    end_chapter: int | None = None
    end_verse: int | None = None

    def __post_init__(self) -> None:
        b = book(self.book)
        if not 1 <= self.chapter <= b.chapters:
            raise ValueError(f"{b.name} has {b.chapters} chapter(s), not {self.chapter}")
        if self.verse is not None and self.verse < 1:
            raise ValueError("verse must be >= 1")
        if self.end_verse is not None:
            if self.verse is None:
                raise ValueError("range needs a start verse")
            ec = self.end_chapter or self.chapter
            if not 1 <= ec <= b.chapters or (ec, self.end_verse) < (self.chapter, self.verse):
                raise ValueError(f"bad range end in {self}")

    @classmethod
    def parse(cls, s: str) -> "Ref":
        m = _RE.match(s.strip().upper())
        if not m or m.group(1) not in BY_CODE:
            raise ValueError(f"not a reference: {s!r}")
        bk, c, v, ec, ev = m.groups()
        c, v = int(c), int(v) if v else None
        ev_i = int(ev) if ev else None
        ec_i = int(ec) if ec else None
        if ec_i == c:
            ec_i = None
        if ev_i is not None and ec_i is None and ev_i == v:
            ev_i = None
        return cls(bk, c, v, ec_i, ev_i)

    @property
    def is_range(self) -> bool:
        return self.end_verse is not None

    def __str__(self) -> str:
        s = f"{self.book}.{self.chapter}"
        if self.verse is not None:
            s += f".{self.verse}"
        if self.end_verse is not None:
            s += "-" + (f"{self.end_chapter}." if self.end_chapter else "") + str(self.end_verse)
        return s

    def display(self) -> str:
        """Human form for the screen: 'John 3:16-18', 'Psalms 23', 'Romans 8:38–9:2'."""
        name = BY_CODE[self.book].name
        if self.verse is None:
            return f"{name} {self.chapter}"
        s = f"{name} {self.chapter}:{self.verse}"
        if self.end_verse is not None:
            s += "–" + (f"{self.end_chapter}:" if self.end_chapter else "") + str(self.end_verse)
        return s


def overlaps(a: "str | Ref", b: "str | Ref") -> bool:
    """Do two references share at least one verse? ("LUK.15.17-20" and "LUK.15.18" do.)"""
    try:
        ra = Ref.parse(a) if isinstance(a, str) else a
        rb = Ref.parse(b) if isinstance(b, str) else b
    except (ValueError, KeyError):
        return False
    if ra.book != rb.book:
        return False

    def span(r: Ref):
        return (r.chapter, r.verse or 1), (r.end_chapter or r.chapter, r.end_verse or r.verse or 999)

    (s1, e1), (s2, e2) = span(ra), span(rb)
    return s1 <= e2 and s2 <= e1
