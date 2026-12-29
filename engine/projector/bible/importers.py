"""Turn published Bible files into pack verses.

Formats:

* ``usfm``  - a folder (or .zip) of USFM book files: what eBible.org and most
  publishers / API.Bible provide. Footnotes, cross references, headings and
  Strong's tags are stripped.
* ``lines`` - one verse per line, "Genesis 1:1<TAB>In the beginning..." (the
  plain-text files from bereanbible.com / majoritybible.com). Book names go
  through the alias dictionary, so most English spellings work.
* ``vpl``   - "GEN 1:1 In the beginning..." (eBible.org verse-per-line).

Every importer yields ``(book, chapter, verse, text)`` and records problems in
an ``ImportReport`` instead of failing on the first odd line.
"""

from __future__ import annotations

import re
import zipfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Iterator

from projector.bible.aliases import resolve_book
from projector.bible.books import BY_CODE
from projector.bible.pack import Verse


@dataclass
class ImportReport:
    skipped_books: set[str] = field(default_factory=set)
    unparsed_lines: list[str] = field(default_factory=list)
    duplicates: list[str] = field(default_factory=list)
    empty: list[str] = field(default_factory=list)
    joined: list[str] = field(default_factory=list)  # "ROM.16.27" printed with ROM.16.26

    def summary(self) -> str:
        parts = []
        if self.skipped_books:
            parts.append(f"skipped non-canon books: {', '.join(sorted(self.skipped_books))}")
        if self.unparsed_lines:
            parts.append(f"{len(self.unparsed_lines)} unparsed lines (first: {self.unparsed_lines[0][:80]!r})")
        if self.duplicates:
            parts.append(f"{len(self.duplicates)} duplicate verses (first: {self.duplicates[0]})")
        if self.empty:
            parts.append(f"{len(self.empty)} empty verses")
        if self.joined:
            parts.append(f"{len(self.joined)} verses joined to the previous one")
        return "; ".join(parts) or "clean"


def dedupe(verses: Iterator[Verse], report: ImportReport) -> list[Verse]:
    seen: dict[tuple[str, int, int], int] = {}
    out: list[Verse] = []
    for b, c, v, t in verses:
        key = (b, c, v)
        if key in seen:
            report.duplicates.append(f"{b}.{c}.{v}")
            continue
        seen[key] = len(out)
        t = " ".join(t.split())
        if not t:
            report.empty.append(f"{b}.{c}.{v}")
        out.append((b, c, v, t))
    return out


# ------------------------------------------------------------------- USFM
# Markers whose whole line is a heading / title / intro, not verse text.
_DROP_LINE = re.compile(
    r"^\\(id|ide|h|toc\d?|toca\d?|mt\d?|mte\d?|ms\d?|mr|s\d?|sr|r|d|sp|cl|cd|rem|sts|restore|"
    r"imt\d?|is\d?|ip|ipi|im|imi|ipq|imq|ipr|iq\d?|ib|ili\d?|iot|io\d?|ior|iex|ie|usfm|qa)\b"
)
_NOTE = re.compile(r"\\(f|fe|x|ef|ex)\s.*?\\\1\*", re.DOTALL)
_WORD_ATTR = re.compile(r"\\\+?w\s+([^|\\]*?)(?:\|[^\\]*)?\\\+?w\*")
_ANY_MARKER = re.compile(r"\\\+?[a-z]+\d*\*?")
_CHAPTER = re.compile(r"\\c\s+(\d+)")
_VERSE = re.compile(r"\\v\s+(\d+)(?:-(\d+))?[a-z]?\s*")


def _clean_usfm(text: str) -> str:
    text = _NOTE.sub(" ", text)
    text = _WORD_ATTR.sub(r"\1", text)
    text = _ANY_MARKER.sub(" ", text)
    text = text.replace("¶", " ")
    text = " ".join(text.split())
    # Removing a character marker can leave "LORD ," (from "\\nd LORD\\nd* ,"): close the gap.
    return re.sub(r"\s+([,.;:!?’”)\]])", r"\1", text)


def parse_usfm(source: str, report: ImportReport) -> Iterator[Verse]:
    m = re.search(r"\\id\s+([0-9A-Z]{3})", source)
    if not m:
        report.unparsed_lines.append("(file without \\id)")
        return
    code = m.group(1)
    if code not in BY_CODE:
        report.skipped_books.add(code)
        return
    # Drop heading/intro lines, keep everything else as one stream.
    body = "\n".join(ln for ln in source.splitlines() if not _DROP_LINE.match(ln.strip()))
    body = _NOTE.sub(" ", body)
    chapter = 0
    pos = 0
    tokens = list(re.finditer(r"\\c\s+\d+|\\v\s+\d+(?:-\d+)?[a-z]?\s*", body))
    current: tuple[int, int] | None = None
    buf: list[str] = []

    def flush() -> Iterator[Verse]:
        if current:
            yield code, current[0], current[1], _clean_usfm(" ".join(buf))

    for tok in tokens:
        if current:
            buf.append(body[pos : tok.start()])
        pos = tok.end()
        cm = _CHAPTER.match(tok.group(0))
        if cm:
            yield from flush()
            current, buf = None, []
            chapter = int(cm.group(1))
            continue
        vm = _VERSE.match(tok.group(0))
        yield from flush()
        v1 = int(vm.group(1))
        v2 = int(vm.group(2)) if vm.group(2) else v1
        current, buf = (chapter, v1), []
        for extra in range(v1 + 1, v2 + 1):  # "\v 1-2" bridged verses
            report.joined.append(f"{code}.{chapter}.{extra}")
    if current:
        buf.append(body[pos:])
        yield from flush()


def import_usfm(path: Path, report: ImportReport) -> list[Verse]:
    def sources() -> Iterator[str]:
        if path.is_file() and path.suffix.lower() == ".zip":
            with zipfile.ZipFile(path) as z:
                for name in sorted(z.namelist()):
                    if name.lower().endswith((".usfm", ".sfm", ".ptx")):
                        yield z.read(name).decode("utf-8-sig")
        elif path.is_dir():
            for p in sorted(path.iterdir()):
                if p.suffix.lower() in (".usfm", ".sfm", ".ptx"):
                    yield p.read_text(encoding="utf-8-sig")
        else:
            yield path.read_text(encoding="utf-8-sig")

    def all_verses() -> Iterator[Verse]:
        for src in sources():
            yield from parse_usfm(src, report)

    return dedupe(all_verses(), report)


def read_text_any(path: Path) -> str:
    """UTF-8 if it decodes, else Windows-1252 (some publishers' .txt files)."""
    raw = path.read_bytes()
    try:
        return raw.decode("utf-8-sig")
    except UnicodeDecodeError:
        return raw.decode("cp1252")


# ------------------------------------------------------------------- lines
_LINE = re.compile(r"^\s*(.+?)\s+(\d+):(\d+)\s*\t\s*(.*)$")


def import_lines(path: Path, report: ImportReport) -> list[Verse]:
    def gen() -> Iterator[Verse]:
        for line in read_text_any(path).splitlines():
            if not line.strip():
                continue
            m = _LINE.match(line)
            if not m:
                report.unparsed_lines.append(line)
                continue
            code = resolve_book(m.group(1))
            if not code:
                report.unparsed_lines.append(line)
                continue
            yield code, int(m.group(2)), int(m.group(3)), m.group(4)

    return dedupe(gen(), report)


# ------------------------------------------------------------------- vpl
_VPL = re.compile(r"^([1-3]?[A-Z]{2,3})\s+(\d+):(\d+)\s+(.*)$")


def import_vpl(path: Path, report: ImportReport) -> list[Verse]:
    def gen() -> Iterator[Verse]:
        for line in read_text_any(path).splitlines():
            if not line.strip():
                continue
            m = _VPL.match(line.strip())
            if not m:
                report.unparsed_lines.append(line)
                continue
            if m.group(1) not in BY_CODE:
                report.skipped_books.add(m.group(1))
                continue
            yield m.group(1), int(m.group(2)), int(m.group(3)), m.group(4)

    return dedupe(gen(), report)


IMPORTERS = {"usfm": import_usfm, "lines": import_lines, "vpl": import_vpl}
