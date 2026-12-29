"""Song library CLI.

    python -m projector.songs import PATH [--format openlp|openlyrics|text|chordpro|usr|easyworship|propresenter6]
                                          [--license ccli|public-domain|church-owned|permission|open] [--dry-run]
    python -m projector.songs list [--license ccli]
    python -m projector.songs show amazing-grace
    python -m projector.songs search "grace how sweet"
    python -m projector.songs validate
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from projector.songs.importers import IMPORTERS, guess_format
from projector.songs.library import SongLibrary, folder_for, save
from projector.songs.model import LICENSE_TYPES, validate


def cmd_import(args) -> int:
    path = Path(args.path)
    fmt = args.format or guess_format(path)
    try:
        songs = IMPORTERS[fmt](path)
    except (OSError, ValueError) as exc:
        print(f"can't import {path} as {fmt}: {exc}", file=sys.stderr)
        return 1
    ok = skipped = 0
    for s in songs:
        if args.license:
            s.license = {**s.license, "type": args.license}
        errs = validate(s)
        if errs == ["CCLI song without a CCLI song number"]:
            s.license = {**s.license, "type": "unknown", "notes": "marked CCLI but the file has no CCLI song number: check it"}
            errs = []
        if errs:
            print(f"  skip  {s.title}: {'; '.join(errs)}")
            skipped += 1
            continue
        if args.dry_run:
            print(f"  ok    {s.title}  ({len(s.sections)} sections, licence {s.license_type}) -> {folder_for(s)}")
        else:
            print(f"  saved {s.title}  -> {save(s)}")
        ok += 1
    print(f"{ok} song(s) {'would be ' if args.dry_run else ''}imported, {skipped} skipped (format: {fmt})")
    return 0 if ok or not songs else 1


def cmd_list(args) -> int:
    lib = SongLibrary.load()
    for s in sorted(lib.songs.values(), key=lambda s: s.title.lower()):
        if args.license and s.license_type != args.license:
            continue
        print(f"{s.id:<40} {s.license_type:<14} {s.title}" + (f"  (CCLI {s.ccli_number})" if s.ccli_number else ""))
    for p in lib.problems:
        print(f"problem: {p}", file=sys.stderr)
    return 0


def cmd_show(args) -> int:
    lib = SongLibrary.load()
    if args.id not in lib.songs:
        hits = lib.search(args.id.replace("-", " "))
        print(f"no song {args.id!r}" + (f"; did you mean: {', '.join(h['id'] for h in hits[:5])}" if hits else ""), file=sys.stderr)
        return 1
    s = lib.get(args.id)
    print(f"{s.title}\n{s.credit()}\n")
    for sec in s.play_order():
        print(f"[{sec.label}]")
        print("\n".join(sec.lines) + "\n")
    return 0


def cmd_search(args) -> int:
    for r in SongLibrary.load().search(args.query):
        print(f"{r['id']:<40} {r['title']}   “{r['line']}”")
    return 0


def cmd_validate(args) -> int:
    lib = SongLibrary.load()
    print(f"{len(lib.songs)} songs; {len(lib.problems)} problem(s)")
    for p in lib.problems:
        print(f"  {p}")
    return 1 if lib.problems else 0


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="python -m projector.songs")
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("import")
    p.add_argument("path")
    p.add_argument("--format", choices=sorted(IMPORTERS))
    p.add_argument("--license", choices=sorted(LICENSE_TYPES), help="set this licence on every imported song")
    p.add_argument("--dry-run", action="store_true")
    p.set_defaults(fn=cmd_import)
    p = sub.add_parser("list")
    p.add_argument("--license", choices=sorted(LICENSE_TYPES))
    p.set_defaults(fn=cmd_list)
    p = sub.add_parser("show")
    p.add_argument("id")
    p.set_defaults(fn=cmd_show)
    p = sub.add_parser("search")
    p.add_argument("query")
    p.set_defaults(fn=cmd_search)
    sub.add_parser("validate").set_defaults(fn=cmd_validate)
    args = ap.parse_args(argv)
    return args.fn(args)


if __name__ == "__main__":
    raise SystemExit(main())
