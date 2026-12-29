"""Translation packs: one folder per translation.

    <CODE>/pack.json        metadata (who published it, license, source, versification)
    <CODE>/verses.tsv.gz    book<TAB>chapter<TAB>verse<TAB>text, one verse per line, canonical order

Packs that may be redistributed (public domain / open license) live in
``data/bibles/`` and are committed. Licensed packs (NIV, NLT, NKJV, TPT, ...) must
set ``"redistributable": false``; the importer then refuses to write them into a
git-tracked folder and they go in ``data/bibles-licensed/`` (ignored by git).
"""

from __future__ import annotations

import gzip
import hashlib
import io
import json
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Iterable, Iterator

from projector.bible.books import BY_CODE

REQUIRED_META = ("code", "name", "language", "license", "source", "redistributable")
VERSES_FILE = "verses.tsv.gz"
META_FILE = "pack.json"

Verse = tuple[str, int, int, str]  # (book code, chapter, verse, text)


@dataclass
class PackMeta:
    code: str
    name: str
    language: str
    license: str
    source: str
    redistributable: bool
    source_url: str = ""
    license_url: str = ""
    versification: str = "english"
    attribution: str = ""  # text the license requires on screen, if any
    notes: str = ""
    verse_count: int = 0
    sha256: str = ""
    joined_verses: list[str] = field(default_factory=list)  # verses printed together with the one before

    @classmethod
    def from_dict(cls, d: dict) -> "PackMeta":
        missing = [k for k in REQUIRED_META if k not in d]
        if missing:
            raise ValueError(f"pack metadata missing {missing}")
        known = {k: v for k, v in d.items() if k in cls.__dataclass_fields__}
        meta = cls(**known)
        meta.code = meta.code.upper()
        return meta


def _sort_key(v: Verse) -> tuple[int, int, int]:
    return (BY_CODE[v[0]].index, v[1], v[2])


def write_pack(folder: Path, meta: PackMeta, verses: Iterable[Verse]) -> PackMeta:
    rows = sorted(verses, key=_sort_key)
    buf = io.StringIO()
    for b, c, v, text in rows:
        clean = " ".join(text.replace("\t", " ").split())
        buf.write(f"{b}\t{c}\t{v}\t{clean}\n")
    raw = buf.getvalue().encode("utf-8")
    meta.verse_count = len(rows)
    meta.sha256 = hashlib.sha256(raw).hexdigest()
    folder.mkdir(parents=True, exist_ok=True)
    # mtime=0 keeps the gzip bytes identical for identical text, so git diffs stay quiet.
    with open(folder / VERSES_FILE, "wb") as fh:
        with gzip.GzipFile(fileobj=fh, mode="wb", mtime=0, compresslevel=9) as gz:
            gz.write(raw)
    (folder / META_FILE).write_text(json.dumps(asdict(meta), indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    return meta


def read_meta(folder: Path) -> PackMeta:
    return PackMeta.from_dict(json.loads((folder / META_FILE).read_text(encoding="utf-8")))


def read_verses(folder: Path) -> Iterator[Verse]:
    with gzip.open(folder / VERSES_FILE, "rt", encoding="utf-8") as fh:
        for line in fh:
            b, c, v, text = line.rstrip("\n").split("\t", 3)
            yield b, int(c), int(v), text


def find_packs(*roots: Path) -> list[Path]:
    out = []
    for root in roots:
        if root.is_dir():
            out += sorted(p.parent for p in root.glob(f"*/{META_FILE}") if (p.parent / VERSES_FILE).exists())
    return out
