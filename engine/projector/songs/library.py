"""The song library: every song file, loaded and searchable.

    data/songs/            public-domain and openly licensed songs (committed)
    data/songs-licensed/   CCLI / church-owned / permission / unknown (never committed)

Search matches titles, first lines and any lyric words; lyric-line lookups are what song
following (Phase 7) builds on.
"""

from __future__ import annotations

import json
import re
from collections import defaultdict
from pathlib import Path

from projector.songs.model import Song, validate

REPO = Path(__file__).resolve().parents[3]
OPEN_DIR = REPO / "data" / "songs"
LICENSED_DIR = REPO / "data" / "songs-licensed"
SUFFIX = ".song.json"

_WORD = re.compile(r"[a-z0-9']+")


def words(text: str) -> list[str]:
    return [w.strip("'") for w in _WORD.findall(text.lower().replace("’", "'")) if w.strip("'")]


def folder_for(song: Song, open_dir: Path = OPEN_DIR, licensed_dir: Path = LICENSED_DIR) -> Path:
    return open_dir if song.shareable else licensed_dir


def save(song: Song, open_dir: Path = OPEN_DIR, licensed_dir: Path = LICENSED_DIR) -> Path:
    errs = validate(song)
    if errs:
        raise ValueError(f"{song.title}: " + "; ".join(errs))
    folder = folder_for(song, open_dir, licensed_dir)
    folder.mkdir(parents=True, exist_ok=True)
    # Never leave a copy in the other folder (e.g. a song re-licensed from public-domain to ccli).
    other = licensed_dir if folder == open_dir else open_dir
    (other / f"{song.id}{SUFFIX}").unlink(missing_ok=True)
    path = folder / f"{song.id}{SUFFIX}"
    path.write_text(json.dumps(song.to_dict(), indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    return path


class SongLibrary:
    def __init__(self, songs: list[Song] | None = None) -> None:
        self.songs: dict[str, Song] = {}
        self.problems: list[str] = []
        self._index: dict[str, set[str]] = defaultdict(set)
        for s in songs or []:
            self.add(s)

    @classmethod
    def load(cls, *folders: Path) -> "SongLibrary":
        lib = cls()
        for folder in folders or (OPEN_DIR, LICENSED_DIR):
            if not folder.is_dir():
                continue
            for p in sorted(folder.rglob(f"*{SUFFIX}")):
                try:
                    song = Song.from_dict(json.loads(p.read_text(encoding="utf-8")))
                except (ValueError, KeyError) as exc:
                    lib.problems.append(f"{p}: {exc}")
                    continue
                errs = validate(song)
                if errs:
                    lib.problems.append(f"{p}: {'; '.join(errs)}")
                    continue
                if song.id in lib.songs:
                    lib.problems.append(f"{p}: duplicate id {song.id}")
                    continue
                lib.add(song)
        return lib

    def add(self, song: Song) -> None:
        self.songs[song.id] = song
        for w in set(words(" ".join([song.title, *song.alternate_titles, *(l for s in song.sections for l in s.lines)]))):
            self._index[w].add(song.id)

    def get(self, sid: str) -> Song:
        try:
            return self.songs[sid]
        except KeyError:
            raise KeyError(f"no song {sid!r}") from None

    def search(self, query: str, limit: int = 10) -> list[dict]:
        """Title / first line / lyric search. Title matches first, then songs with the exact phrase."""
        terms = words(query)
        if not terms:
            return []
        sets = sorted((self._index.get(t, set()) for t in terms), key=len)
        hits = set.intersection(*sets) if sets else set()
        phrase = " ".join(terms)

        def rank(sid: str) -> tuple:
            s = self.songs[sid]
            title = " ".join(words(s.title))
            in_title = phrase in title or any(phrase in " ".join(words(a)) for a in s.alternate_titles)
            line = next((l for _, _, l in s.numbered_lines() if phrase in " ".join(words(l))), "")
            return (0 if in_title else 1 if line else 2, s.title.lower())

        out = []
        for sid in sorted(hits, key=rank)[:limit]:
            s = self.songs[sid]
            match = next((l for _, _, l in s.numbered_lines() if phrase in " ".join(words(l))), s.first_line())
            out.append({"id": sid, "title": s.title, "authors": s.authors, "line": match, "license": s.license_type})
        return out
