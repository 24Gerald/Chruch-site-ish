"""Song importers. Each returns a list of ``Song`` (the licence defaults to ``unknown``
unless the file says otherwise, e.g. CCLI SongSelect files are ``ccli``).

=================  =========================================================  ===============
format             what                                                       tested against
=================  =========================================================  ===============
``text``           plain text: optional "Title: / Author: ..." lines, then    own examples
                   blocks separated by blank lines, each optionally headed
                   "Verse 1", "[Chorus]", "Bridge:" ...; also SongSelect .txt
``chordpro``       ChordPro (.cho .chopro .pro): {title:} {soc} [G] chords     own examples
``openlyrics``     OpenLyrics XML (.xml): OpenLP's export, also others        spec examples
``openlp``         OpenLP's own database (songs.sqlite)                       built to OpenLP's schema
``usr``            CCLI SongSelect .usr (SongShow Plus format)                spec examples
``easyworship``    EasyWorship 6/7 database folder (Songs.db + SongWords.db)  NOT real files yet
``propresenter6``  ProPresenter 6 .pro6 files                                 NOT real files yet
=================  =========================================================  ===============

ProPresenter 7 uses a binary format: export songs from ProPresenter as text and use ``text``.
"""

from __future__ import annotations

import base64
import re
import sqlite3
import xml.etree.ElementTree as ET
from pathlib import Path

from projector.songs.model import Section, Song, section_type, slugify

_META = {"title": "title", "author": "authors", "authors": "authors", "words": "authors", "year": "year", "copyright": "copyright",
         "ccli": "ccli", "ccli song": "ccli", "ccli number": "ccli", "license": "license", "licence": "license", "order": "order",
         "alternate title": "alt", "also known as": "alt", "source": "source"}


# ------------------------------------------------------------------ helpers
def _clean_line(s: str) -> str:
    return re.sub(r"\s+", " ", s.replace("\u00a0", " ")).strip()


def _new_section(kind: str, sid: str, label: str, lines: list[str], existing: list[Section], counters: dict) -> tuple[str, bool]:
    """Add a section (or find an identical one already there). Returns (id, is_new)."""
    lines = [_clean_line(x) for x in lines if _clean_line(x)]
    for s in existing:
        if s.type == kind and s.lines == lines:
            return s.id, False  # a chorus written out again: same section, sung again
    if not sid:
        counters[kind] = counters.get(kind, 0) + 1
        sid = {"verse": "v", "chorus": "c", "pre-chorus": "p", "bridge": "b", "tag": "t", "intro": "i", "ending": "e"}.get(kind, "o") + str(counters[kind])
    base, n = sid, 2
    while any(s.id == sid for s in existing):
        sid, n = f"{base}-{n}", n + 1
    if not label:
        label = {"v": "Verse", "c": "Chorus", "p": "Pre-chorus", "b": "Bridge", "t": "Tag", "i": "Intro", "e": "Ending"}.get(sid[0], "Part") + (" " + re.sub(r"\D", "", base) if re.sub(r"\D", "", base) else "")
    existing.append(Section(sid, kind, label.strip(), lines))
    return sid, True


def _finish(title: str, sections: list[Section], order: list[str], **kw) -> Song:
    # Only keep an explicit order if it adds something (repeats or a different sequence).
    if order == [s.id for s in sections]:
        order = []
    return Song(id=slugify(title), title=title.strip(), sections=sections, order=order, **kw)


def rtf_to_text(rtf: str) -> str:
    """Minimal RTF -> plain text (enough for song lyrics from EasyWorship / ProPresenter)."""
    out, stack, skip = [], [], False
    i, n = 0, len(rtf)
    ignore_groups = ("fonttbl", "colortbl", "stylesheet", "info", "pict", "*")
    while i < n:
        ch = rtf[i]
        if ch == "{":
            stack.append(skip)
            m = re.match(r"\{\\(\*|[a-z]+)", rtf[i:])
            if m and m.group(1) in ignore_groups:
                skip = True
            i += 1
        elif ch == "}":
            skip = stack.pop() if stack else False
            i += 1
        elif ch == "\\":
            m = re.match(r"\\([a-z]+)(-?\d+)? ?|\\'([0-9a-f]{2})|\\(.)", rtf[i:], re.I)
            if not m:
                i += 1
                continue
            word, arg, hexch, sym = m.groups()
            if not skip:
                if word in ("par", "line"):
                    out.append("\n")
                elif word == "tab":
                    out.append(" ")
                elif word == "u" and arg:
                    out.append(chr(int(arg) % 65536))
                    # skip the fallback character after \uN
                    end = i + m.end()
                    if end < n and rtf[end] not in "\\{}":
                        i = end + 1
                        continue
                elif hexch:
                    out.append(bytes([int(hexch, 16)]).decode("cp1252", errors="replace"))
                elif sym in ("\\", "{", "}"):
                    out.append(sym)
            i += m.end()
        else:
            if not skip and ch not in "\r\n":
                out.append(ch)
            i += 1
    return "".join(out)


# ------------------------------------------------------------------ plain text (+ SongSelect .txt)
def parse_text(text: str, fallback_title: str = "") -> Song:
    raw = text.replace("\r\n", "\n").replace("\r", "\n")
    lines = raw.split("\n")
    meta: dict[str, object] = {"authors": [], "alt": []}
    # SongSelect .txt footer: "CCLI Song # 123", authors "A | B", "© ...", "CCLI License # ..."
    ccli_at = next((i for i, l in enumerate(lines) if re.match(r"^\s*CCLI Song\s*#", l, re.I)), None)
    if ccli_at is not None:
        footer = [l.strip() for l in lines[ccli_at:] if l.strip()]
        lines = lines[:ccli_at]
        meta["ccli"] = re.sub(r"\D", "", footer[0]) or None
        for f in footer[1:]:
            if f.startswith("©") or f.lower().startswith("copyright"):
                meta["copyright"] = f.lstrip("©").strip()
            elif re.match(r"^(for use solely|ccli licen[cs]e|www\.)", f, re.I):
                continue
            elif not meta["authors"]:
                meta["authors"] = [a.strip() for a in f.split("|") if a.strip()]
        meta["license"] = "ccli"
    # header "Key: value" lines
    body_start = 0
    for i, l in enumerate(lines):
        m = re.match(r"^\s*([A-Za-z ]{2,16}):\s*(.*)$", l)
        if m and m.group(1).strip().lower() in _META:
            key = _META[m.group(1).strip().lower()]
            val = m.group(2).strip()
            if key == "authors":
                meta["authors"] = [a.strip() for a in re.split(r"[|;]|\band\b", val) if a.strip()]
            elif key == "alt":
                meta["alt"].append(val)  # type: ignore[union-attr]
            else:
                meta[key] = val
            body_start = i + 1
        elif l.strip() == "" and body_start == i:
            body_start = i + 1
        else:
            break
    blocks: list[list[str]] = []
    cur: list[str] = []
    for l in lines[body_start:]:
        if l.strip():
            cur.append(l.rstrip())
        elif cur:
            blocks.append(cur)
            cur = []
    if cur:
        blocks.append(cur)
    title = str(meta.get("title") or "")
    # SongSelect / simple files: a one-line first block that isn't a section label is the title
    if not title and blocks and len(blocks[0]) == 1 and section_type(blocks[0][0])[0] == "other" and not re.match(r"^\[.*\]$", blocks[0][0].strip()):
        title = blocks.pop(0)[0].strip()
    title = title or fallback_title or (blocks[0][0] if blocks else "Untitled")
    sections: list[Section] = []
    order: list[str] = []
    counters: dict = {}
    for b in blocks:
        head = b[0].strip()
        kind, sid = section_type(head)
        is_label = kind != "other" or re.match(r"^\[.+\]$", head) is not None
        if is_label:
            label = head.strip("[]:").strip()
            body = b[1:]
            if not body:  # "Chorus" on its own: sing it again
                prior = next((s for s in sections if s.type == kind and (not sid or s.id == sid or sid.rstrip("0123456789") == s.id)), None)
                if prior:
                    order.append(prior.id)
                continue
            if sid and not re.search(r"\d", sid) and kind != "chorus":
                sid = ""
            if sid == "c" and any(s.id == "c" for s in sections):
                sid = ""
            sid_out, _ = _new_section(kind, sid if kind != "other" else "", label.title() if label.islower() else label, body, sections, counters)
        else:
            sid_out, _ = _new_section("verse", "", "", b, sections, counters)
        order.append(sid_out)
    explicit = str(meta.get("order") or "").split()
    if explicit and all(any(s.id == o.lower() for s in sections) for o in explicit):
        order = [o.lower() for o in explicit]
    lic = str(meta.get("license") or "unknown").lower()
    year = meta.get("year")
    return _finish(
        title, sections, order,
        alternate_titles=list(meta["alt"]),  # type: ignore[arg-type]
        authors=list(meta["authors"]),  # type: ignore[arg-type]
        year=int(year) if isinstance(year, str) and year.isdigit() else None,
        copyright=str(meta.get("copyright") or ""),
        ccli_number=str(meta["ccli"]) if meta.get("ccli") else None,
        license={"type": lic if lic in ("public-domain", "open", "ccli", "church-owned", "permission") else "unknown", "holder": "", "notes": ""},
        source=str(meta.get("source") or ""),
    )


def import_text(path: Path) -> list[Song]:
    files = sorted(f for f in path.iterdir() if f.suffix.lower() in (".txt", "")) if path.is_dir() else [path]
    return [parse_text(_read(f), f.stem) for f in files if f.is_file()]


def _read(path: Path) -> str:
    raw = path.read_bytes()
    for enc in ("utf-8-sig", "utf-16"):
        try:
            return raw.decode(enc)
        except UnicodeDecodeError:
            continue
    return raw.decode("cp1252", errors="replace")


# ------------------------------------------------------------------ ChordPro
def parse_chordpro(text: str, fallback_title: str = "") -> Song:
    meta: dict = {"authors": []}
    sections: list[Section] = []
    order: list[str] = []
    counters: dict = {}
    cur: list[str] = []
    cur_kind, cur_label = "verse", ""

    def flush():
        nonlocal cur, cur_kind, cur_label
        if any(x.strip() for x in cur):
            sid, _ = _new_section(cur_kind, "", cur_label, cur, sections, counters)
            order.append(sid)
        cur, cur_kind, cur_label = [], "verse", ""

    for raw in text.replace("\r\n", "\n").split("\n"):
        line = raw.strip()
        if line.startswith("#"):
            continue
        m = re.match(r"^\{\s*([a-z_]+)\s*(?::\s*(.*?))?\s*\}$", line, re.I)
        if m:
            d, arg = m.group(1).lower(), (m.group(2) or "").strip()
            if d in ("title", "t"):
                meta["title"] = arg
            elif d in ("artist", "composer", "lyricist", "subtitle", "st"):
                if d != "subtitle" and d != "st":
                    meta["authors"].append(arg)
            elif d == "copyright":
                meta["copyright"] = arg
            elif d == "ccli":
                meta["ccli"] = arg
            elif d in ("start_of_chorus", "soc", "start_of_verse", "sov", "start_of_bridge", "sob"):
                flush()
                cur_kind = {"soc": "chorus", "start_of_chorus": "chorus", "sob": "bridge", "start_of_bridge": "bridge"}.get(d, "verse")
                cur_label = arg
            elif d in ("end_of_chorus", "eoc", "end_of_verse", "eov", "end_of_bridge", "eob"):
                flush()
            elif d in ("comment", "c", "ci", "comment_italic"):
                flush()
                k, _ = section_type(arg)
                cur_kind, cur_label = (k if k != "other" else "verse"), arg
            elif d == "chorus":  # sing the chorus again
                flush()
                ch = next((s for s in sections if s.type == "chorus"), None)
                if ch:
                    order.append(ch.id)
            continue
        if not line:
            flush()
            continue
        cur.append(re.sub(r"\[[^\]]*\]", "", raw))  # drop chords
    flush()
    return _finish(meta.get("title") or fallback_title or "Untitled", sections, order, authors=meta["authors"],
                   copyright=meta.get("copyright", ""), ccli_number=meta.get("ccli") or None,
                   license={"type": "ccli" if meta.get("ccli") else "unknown", "holder": "", "notes": ""})


def import_chordpro(path: Path) -> list[Song]:
    files = sorted(f for f in path.iterdir() if f.suffix.lower() in (".cho", ".chopro", ".chordpro", ".crd", ".pro")) if path.is_dir() else [path]
    out = []
    for f in files:
        if b"\x00" in f.read_bytes()[:4096]:
            raise ValueError(f"{f.name} is a binary file (ProPresenter 7 uses .pro too): export the song from ProPresenter as text and import that")
        out.append(parse_chordpro(_read(f), f.stem))
    return out


# ------------------------------------------------------------------ OpenLyrics
_OL = "{http://openlyrics.info/namespace/2009/song}"


def _ol_text(el: ET.Element) -> str:
    out = [el.text or ""]
    for child in el:
        tag = child.tag.replace(_OL, "")
        if tag == "br":
            out.append("\n")
        elif tag in ("chord", "comment"):
            pass
        else:
            out.append(_ol_text(child))
        out.append(child.tail or "")
    return "".join(out)


def parse_openlyrics(xml: str, fallback_title: str = "") -> Song:
    root = ET.fromstring(xml)
    ns = _OL if root.tag.startswith(_OL) else ""
    props = root.find(f"{ns}properties")
    titles = [t.text or "" for t in props.iter(f"{ns}title")] if props is not None else []
    authors = [a.text or "" for a in props.iter(f"{ns}author")] if props is not None else []
    copyright_ = (props.findtext(f"{ns}copyright") or "") if props is not None else ""
    ccli = (props.findtext(f"{ns}ccliNo") or "") if props is not None else ""
    order = ((props.findtext(f"{ns}verseOrder") or "") if props is not None else "").lower().split()
    released = (props.findtext(f"{ns}released") or "") if props is not None else ""
    sections: list[Section] = []
    for v in root.iter(f"{ns}verse"):
        name = (v.get("name") or "v").lower()
        kind, _ = section_type(name)
        kind = kind if kind != "other" else {"v": "verse", "c": "chorus", "b": "bridge", "p": "pre-chorus", "e": "ending", "i": "intro"}.get(name[:1], "other")
        lines: list[str] = []
        for ls in v.iter(f"{ns}lines"):
            lines += _ol_text(ls).split("\n")
        if any(x.strip() for x in lines):
            label = {"v": "Verse", "c": "Chorus", "b": "Bridge", "p": "Pre-chorus", "e": "Ending", "i": "Intro"}.get(name[:1], name.title())
            num = re.sub(r"\D", "", name)
            sections.append(Section(name, kind, f"{label} {num}".strip(), [_clean_line(x) for x in lines if _clean_line(x)]))
    order = [o for o in order if any(s.id == o for s in sections)]
    return _finish(titles[0] if titles else fallback_title or "Untitled", sections, order, alternate_titles=titles[1:], authors=[a for a in authors if a],
                   year=int(released[:4]) if released[:4].isdigit() else None, copyright=copyright_, ccli_number=ccli or None,
                   license={"type": "ccli" if ccli else "unknown", "holder": "", "notes": ""})


def import_openlyrics(path: Path) -> list[Song]:
    files = sorted(path.glob("*.xml")) if path.is_dir() else [path]
    return [parse_openlyrics(_read(f), f.stem) for f in files]


# ------------------------------------------------------------------ OpenLP database
def import_openlp(path: Path) -> list[Song]:
    """OpenLP's songs.sqlite (Windows: %APPDATA%\\openlp\\data\\songs\\songs.sqlite)."""
    con = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
    con.row_factory = sqlite3.Row
    authors: dict[int, list[str]] = {}
    try:
        for r in con.execute("SELECT s.song_id, a.display_name FROM authors_songs s JOIN authors a ON a.id = s.author_id"):
            authors.setdefault(r["song_id"], []).append(r["display_name"])
    except sqlite3.Error:
        pass
    songs = []
    for r in con.execute("SELECT * FROM songs"):
        keys = r.keys()
        root = ET.fromstring(r["lyrics"])
        sections: list[Section] = []
        for v in root.iter("verse"):
            t = (v.get("type") or "v").lower()
            label = v.get("label") or "1"
            kind = {"v": "verse", "c": "chorus", "b": "bridge", "p": "pre-chorus", "i": "intro", "e": "ending"}.get(t, "other")
            sid = f"{t}{label}".lower()
            text = (v.text or "").replace("[---]", "\n")
            text = re.sub(r"\{/?[a-z]+\}", "", text)  # OpenLP formatting tags like {r}{/r}
            lines = [_clean_line(x) for x in text.split("\n") if _clean_line(x)]
            name = {"v": "Verse", "c": "Chorus", "b": "Bridge", "p": "Pre-chorus", "i": "Intro", "e": "Ending"}.get(t, "Part")
            sections.append(Section(sid, kind, f"{name} {label}", lines))
        order = [o for o in (r["verse_order"] or "").lower().split() if any(s.id == o for s in sections)]
        ccli = (r["ccli_number"] if "ccli_number" in keys else "") or ""
        songs.append(_finish(r["title"], sections, order,
                             alternate_titles=[r["alternate_title"]] if "alternate_title" in keys and r["alternate_title"] else [],
                             authors=authors.get(r["id"], []), copyright=(r["copyright"] if "copyright" in keys else "") or "",
                             ccli_number=str(ccli) or None, source=f"OpenLP: {path.name}",
                             license={"type": "ccli" if ccli else "unknown", "holder": "", "notes": ""}))
    con.close()
    return songs


# ------------------------------------------------------------------ SongSelect .usr
def parse_usr(text: str) -> Song:
    vals: dict[str, str] = {}
    ccli = None
    for line in text.replace("\r\n", "\n").split("\n"):
        m = re.match(r"^\[S A?(\d+)\]", line.strip())
        if m:
            ccli = m.group(1)
            continue
        if "=" in line:
            k, v = line.split("=", 1)
            vals[k.strip().lower()] = v
    fields = vals.get("fields", "").split("/t")
    words = vals.get("words", "").split("/t")
    sections: list[Section] = []
    order: list[str] = []
    counters: dict = {}
    for label, body in zip(fields, words):
        kind, sid = section_type(label)
        lines = body.split("/n")
        sid_out, _ = _new_section(kind if kind != "other" else "verse", sid if re.search(r"\d", sid) or kind == "chorus" else "", label, lines, sections, counters)
        order.append(sid_out)
    authors = [a.strip() for a in vals.get("author", "").split("|") if a.strip()]
    return _finish(vals.get("title", "Untitled"), sections, order, authors=authors, copyright=vals.get("copyright", "").strip(),
                   ccli_number=ccli, license={"type": "ccli" if ccli else "unknown", "holder": vals.get("admin", "").strip(), "notes": ""},
                   source="CCLI SongSelect (.usr)")


def import_usr(path: Path) -> list[Song]:
    files = sorted(path.glob("*.usr")) if path.is_dir() else [path]
    return [parse_usr(_read(f)) for f in files]


# ------------------------------------------------------------------ EasyWorship 6/7 (best effort)
def import_easyworship(path: Path) -> list[Song]:
    """EasyWorship 6/7 keeps songs in a database folder (e.g. ...\\Databases\\Data) with
    Songs.db (table ``song``) and SongWords.db (table ``word``, RTF lyrics).
    Written from the commonly documented layout; check the result after importing."""
    folder = path if path.is_dir() else path.parent
    songs_db, words_db = folder / "Songs.db", folder / "SongWords.db"
    if not songs_db.exists() or not words_db.exists():
        raise FileNotFoundError(f"expected Songs.db and SongWords.db in {folder}")
    sc = sqlite3.connect(f"file:{songs_db}?mode=ro", uri=True)
    sc.row_factory = sqlite3.Row
    wc = sqlite3.connect(f"file:{words_db}?mode=ro", uri=True)
    words = {r[0]: r[1] for r in wc.execute("SELECT song_id, words FROM word")}
    out = []
    for r in sc.execute("SELECT rowid AS id, * FROM song"):
        keys = r.keys()
        text = rtf_to_text(words.get(r["id"], "") or "")
        song = parse_text(text, r["title"])
        song.title = r["title"]
        song.id = slugify(r["title"])
        song.authors = [a.strip() for a in re.split(r"[;|,]", (r["author"] if "author" in keys else "") or "") if a.strip()]
        song.copyright = (r["copyright"] if "copyright" in keys else "") or ""
        ref = (r["reference_number"] if "reference_number" in keys else "") or ""
        song.ccli_number = str(ref) if str(ref).strip() else None
        song.license = {"type": "ccli" if song.ccli_number else "unknown", "holder": (r["administrator"] if "administrator" in keys else "") or "", "notes": ""}
        song.source = "EasyWorship database"
        out.append(song)
    return out


# ------------------------------------------------------------------ ProPresenter 6 (best effort)
def parse_pro6(xml: str, fallback_title: str = "") -> Song:
    root = ET.fromstring(xml)
    title = root.get("CCLISongTitle") or fallback_title or "Untitled"
    authors = [a.strip() for a in (root.get("CCLIAuthor") or "").split(",") if a.strip()]
    ccli = root.get("CCLISongNumber") or None
    copyright_ = " ".join(x for x in [root.get("CCLICopyrightYear") or "", root.get("CCLIPublisher") or ""] if x)
    sections: list[Section] = []
    order: list[str] = []
    counters: dict = {}
    for grp in root.iter("RVSlideGrouping"):
        name = grp.get("name") or ""
        lines: list[str] = []
        for te in grp.iter("RVTextElement"):
            plain = next((n.text for n in te.iter("NSString") if n.get("rvXMLIvarName") == "PlainText" and n.text), None)
            if plain:
                text = base64.b64decode(plain).decode("utf-8", errors="replace")
            elif te.get("RTFData"):
                text = rtf_to_text(base64.b64decode(te.get("RTFData")).decode("cp1252", errors="replace"))
            else:
                continue
            lines += text.split("\n")
        if not any(x.strip() for x in lines):
            continue
        kind, sid = section_type(name)
        sid_out, _ = _new_section(kind if kind != "other" else "verse", sid if re.search(r"\d", sid) or kind == "chorus" else "", name, lines, sections, counters)
        order.append(sid_out)
    return _finish(title, sections, order, authors=authors, copyright=copyright_, ccli_number=ccli,
                   license={"type": "ccli" if ccli else "unknown", "holder": "", "notes": ""}, source="ProPresenter 6")


def import_propresenter6(path: Path) -> list[Song]:
    files = sorted(path.glob("*.pro6")) if path.is_dir() else [path]
    return [parse_pro6(_read(f), f.stem) for f in files]


IMPORTERS = {
    "text": import_text,
    "chordpro": import_chordpro,
    "openlyrics": import_openlyrics,
    "openlp": import_openlp,
    "usr": import_usr,
    "easyworship": import_easyworship,
    "propresenter6": import_propresenter6,
}


def guess_format(path: Path) -> str:
    if path.is_dir():
        if (path / "Songs.db").exists():
            return "easyworship"
        exts = {p.suffix.lower() for p in path.iterdir()}
        for ext, fmt in ((".usr", "usr"), (".pro6", "propresenter6"), (".xml", "openlyrics"), (".cho", "chordpro"), (".chopro", "chordpro")):
            if ext in exts:
                return fmt
        return "text"
    ext = path.suffix.lower()
    return {".sqlite": "openlp", ".xml": "openlyrics", ".usr": "usr", ".pro6": "propresenter6", ".cho": "chordpro",
            ".chopro": "chordpro", ".chordpro": "chordpro", ".crd": "chordpro", ".pro": "chordpro", ".db": "easyworship"}.get(ext, "text")
