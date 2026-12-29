"""Songs.

One JSON file per song (``<id>.song.json``)::

    {
      "id": "amazing-grace",
      "title": "Amazing Grace",
      "alternate_titles": [],
      "authors": ["John Newton"],
      "year": 1779,
      "copyright": "Public domain",
      "ccli_number": null,
      "license": {"type": "public-domain", "holder": "", "notes": ""},
      "source": "where this text came from",
      "language": "en",
      "sections": [
        {"id": "v1", "type": "verse", "label": "Verse 1", "lines": ["Amazing grace! how sweet the sound", "..."]},
        {"id": "c",  "type": "chorus", "label": "Chorus", "lines": ["..."]}
      ],
      "order": ["v1", "c", "v2", "c"]
    }

``license.type`` is one of LICENSE_TYPES. Songs whose licence doesn't allow sharing
(``ccli``, ``church-owned``, ``permission``, ``unknown``) live in ``data/songs-licensed/``,
which git ignores; only ``public-domain`` and ``open`` songs are committed in ``data/songs/``.

Line numbers (used by song following and the test corpus, e.g. ``song:amazing-grace#3``)
count the lines of each section once, in the order the sections are written, from 1.
"""

from __future__ import annotations

import re
import unicodedata
from dataclasses import asdict, dataclass, field

LICENSE_TYPES = {
    "public-domain": "public domain (free to use and share)",
    "open": "open licence that allows sharing (say which in notes)",
    "ccli": "covered by the church's CCLI licence (report usage)",
    "church-owned": "written by / owned by the church",
    "permission": "used with the writer's permission",
    "unknown": "licence not checked yet",
}
SHAREABLE = {"public-domain", "open"}
SECTION_TYPES = {"verse", "chorus", "pre-chorus", "bridge", "tag", "intro", "ending", "other"}
_TYPE_LETTER = {"verse": "v", "chorus": "c", "pre-chorus": "p", "bridge": "b", "tag": "t", "intro": "i", "ending": "e", "other": "o"}


def slugify(text: str) -> str:
    t = unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode().lower()
    t = re.sub(r"[^a-z0-9]+", "-", t).strip("-")
    return t or "song"


def section_type(label: str) -> tuple[str, str]:
    """("Verse 2" | "V2" | "Chorus" | "[Bridge]" | "Pre-Chorus" ...) -> (type, id like "v2")."""
    lab = label.strip().strip("[]():").strip().lower()
    m = re.match(r"^(verse|v|chorus|c|refrain|r|pre[- ]?chorus|p|bridge|b|tag|t|intro|i|ending|end|outro|e|other|o)\s*\.?\s*(\d*)\s*$", lab)
    if not m:
        return "other", ""
    word, num = m.groups()
    kind = {
        "v": "verse", "verse": "verse", "c": "chorus", "chorus": "chorus", "refrain": "chorus", "r": "chorus",
        "p": "pre-chorus", "b": "bridge", "bridge": "bridge", "t": "tag", "tag": "tag", "i": "intro", "intro": "intro",
        "e": "ending", "ending": "ending", "end": "ending", "outro": "ending", "o": "other", "other": "other",
    }.get(word, "pre-chorus" if word.startswith("pre") else "other")
    return kind, _TYPE_LETTER[kind] + num


@dataclass
class Section:
    id: str
    type: str
    label: str
    lines: list[str]


@dataclass
class Song:
    id: str
    title: str
    sections: list[Section]
    order: list[str] = field(default_factory=list)
    alternate_titles: list[str] = field(default_factory=list)
    authors: list[str] = field(default_factory=list)
    year: int | None = None
    copyright: str = ""
    ccli_number: str | None = None
    license: dict = field(default_factory=lambda: {"type": "unknown", "holder": "", "notes": ""})
    source: str = ""
    language: str = "en"

    # ------------------------------------------------------------ derived
    @property
    def license_type(self) -> str:
        return self.license.get("type", "unknown")

    @property
    def shareable(self) -> bool:
        return self.license_type in SHAREABLE

    def section(self, sid: str) -> Section:
        for s in self.sections:
            if s.id == sid:
                return s
        raise KeyError(f"{self.id}: no section {sid!r}")

    def play_order(self) -> list[Section]:
        """Sections in the order they're sung (the written order if none is given)."""
        return [self.section(s) for s in self.order] if self.order else list(self.sections)

    def numbered_lines(self) -> list[tuple[int, str, str]]:
        """(line number, section id, text) for every line, each section counted once."""
        out, n = [], 0
        for s in self.sections:
            for line in s.lines:
                n += 1
                out.append((n, s.id, line))
        return out

    def first_line(self) -> str:
        return self.sections[0].lines[0] if self.sections and self.sections[0].lines else ""

    def section_first_line(self) -> dict[str, int]:
        first, n = {}, 1
        for s in self.sections:
            first[s.id] = n
            n += len(s.lines)
        return first

    def slides(self, max_lines: int = 4) -> list[dict]:
        """Slides in sung order: each section, split into pieces of at most ``max_lines`` lines.

        Each slide says which song lines it holds (``first_line`` .. ``last_line``), so a
        repeated chorus is several slides with the same line numbers."""
        out = []
        first = self.section_first_line()
        for s in self.play_order():
            chunks = [s.lines[i : i + max_lines] for i in range(0, len(s.lines), max_lines)] or [[]]
            for k, chunk in enumerate(chunks):
                label = s.label + (f" ({k + 1}/{len(chunks)})" if len(chunks) > 1 else "")
                start = first[s.id] + k * max_lines
                out.append({"section": s.id, "label": label, "lines": chunk, "first_line": start, "last_line": start + len(chunk) - 1})
        return out

    def credit(self, church_ccli_licence: str = "") -> str:
        """The line a licence asks for on lyric slides."""
        who = ", ".join(self.authors)
        if self.license_type == "ccli":
            parts = [who, f"© {self.copyright}" if self.copyright and not self.copyright.startswith("©") else self.copyright]
            if self.ccli_number:
                parts.append(f"CCLI Song # {self.ccli_number}")
            if church_ccli_licence:
                parts.append(f"CCLI Licence # {church_ccli_licence}")
            return " · ".join(p for p in parts if p)
        if self.license_type == "public-domain":
            return " · ".join(p for p in [who, str(self.year) if self.year else "", "Public domain"] if p)
        return " · ".join(p for p in [who, self.copyright] if p)

    # ------------------------------------------------------------ io
    def to_dict(self) -> dict:
        return asdict(self)

    @classmethod
    def from_dict(cls, d: dict) -> "Song":
        secs = [Section(s["id"], s.get("type", "other"), s.get("label", s["id"]), list(s.get("lines", []))) for s in d.get("sections", [])]
        known = {k: d[k] for k in ("alternate_titles", "authors", "year", "copyright", "ccli_number", "license", "source", "language") if k in d}
        return cls(id=d["id"], title=d["title"], sections=secs, order=list(d.get("order", [])), **known)


def validate(song: Song) -> list[str]:
    errs = []
    if not song.title.strip():
        errs.append("no title")
    if not re.fullmatch(r"[a-z0-9][a-z0-9._-]*", song.id):
        errs.append(f"bad id {song.id!r} (lower-case letters, digits, - . _)")
    if not song.sections:
        errs.append("no sections")
    ids = [s.id for s in song.sections]
    if len(set(ids)) != len(ids):
        errs.append("duplicate section ids")
    for s in song.sections:
        if s.type not in SECTION_TYPES:
            errs.append(f"section {s.id}: unknown type {s.type!r}")
        if not any(line.strip() for line in s.lines):
            errs.append(f"section {s.id}: no lyrics")
    for o in song.order:
        if o not in ids:
            errs.append(f"order mentions {o!r}, which isn't a section")
    if song.license_type not in LICENSE_TYPES:
        errs.append(f"licence type must be one of {sorted(LICENSE_TYPES)}")
    if song.license_type == "ccli" and not song.ccli_number:
        errs.append("CCLI song without a CCLI song number")
    return errs
