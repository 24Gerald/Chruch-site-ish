"""Bible data CLI.

    python -m projector.bible import usfm path/to/usfm-folder-or.zip --meta packs/KJV.meta.json
    python -m projector.bible list
    python -m projector.bible show JHN.3.16-18 -t KJV
    python -m projector.bible compare BSB --against KJV
    python -m projector.bible bench
    python -m projector.bible fetch [KJV WEB ...]     # download + import the free translations
"""

from __future__ import annotations

import argparse
import json
import random
import sys
import time
from pathlib import Path

from projector.bible.books import BOOKS
from projector.bible.importers import IMPORTERS, ImportReport
from projector.bible.pack import PackMeta, write_pack
from projector.bible.refs import Ref
from projector.bible.store import DEFAULT_ROOTS, BibleStore


def cmd_import(args: argparse.Namespace) -> int:
    meta = PackMeta.from_dict(json.loads(Path(args.meta).read_text(encoding="utf-8")))
    open_root, licensed_root = DEFAULT_ROOTS
    root = Path(args.out) if args.out else (open_root if meta.redistributable else licensed_root)
    if not meta.redistributable and root.resolve() == open_root.resolve():
        print(f"{meta.code} is not redistributable; it can't go in {open_root} (committed to git).", file=sys.stderr)
        return 2
    report = ImportReport()
    verses = IMPORTERS[args.format](Path(args.source), report)
    meta.joined_verses = sorted(set(report.joined))
    meta = write_pack(root / meta.code, meta, verses)
    print(f"{meta.code}: {meta.verse_count} verses -> {root / meta.code}")
    print(f"import report: {report.summary()}")
    if meta.verse_count < 31000:
        print("warning: a full Protestant Bible has about 31,100 verses; check the source", file=sys.stderr)
    return 0


def cmd_list(args: argparse.Namespace) -> int:
    store = BibleStore.load_default()
    if not store.translations:
        print("no packs installed; see data/bibles/README.md")
    for code in store.translations:
        m = store.meta(code)
        print(f"{code:<6} {m.verse_count:>6} verses  {m.license:<20} {m.name}")
    return 0


def cmd_show(args: argparse.Namespace) -> int:
    store = BibleStore.load_default()
    used, fell_back = store.resolve(args.translation)
    if fell_back:
        print(f"({args.translation} not installed, showing {used})")
    p = store.get(args.ref, used)
    print(f"{p.ref.display()} ({used})")
    for c, v, t in p.verses:
        print(f"  {c}:{v} {t}")
    if p.missing:
        print(f"  not in {used}: {', '.join(p.missing)}")
    return 0 if p.found else 1


def cmd_compare(args: argparse.Namespace) -> int:
    store = BibleStore.load_default()
    for k, refs in store.compare(args.translation, args.against).items():
        print(f"{k}: {len(refs)}{'  ' + ' '.join(refs[:40]) if refs else ''}")
    return 0


def cmd_bench(args: argparse.Namespace) -> int:
    t0 = time.perf_counter()
    store = BibleStore.load_default()
    load_s = time.perf_counter() - t0
    if not store.translations:
        print("no packs installed")
        return 1
    rng = random.Random(1)
    refs = []
    for _ in range(args.n):
        b = rng.choice(BOOKS)
        c = rng.randint(1, b.chapters)
        n = store.chapter_length(b.code, c) or 1
        v = rng.randint(1, n)
        refs.append(Ref(b.code, c, v, None, min(v + rng.randint(0, 3), n) if rng.random() < 0.3 else None))
    codes = store.translations
    t0 = time.perf_counter_ns()
    for i, r in enumerate(refs):
        store.get(r, codes[i % len(codes)])
    per_us = (time.perf_counter_ns() - t0) / len(refs) / 1000
    print(f"loaded {len(codes)} translations in {load_s:.2f}s; {len(refs)} lookups, {per_us:.1f} µs each")
    return 0 if per_us < 1000 else 1


def cmd_fetch(args: argparse.Namespace) -> int:
    import urllib.request

    open_root = DEFAULT_ROOTS[0]
    sources = json.loads((open_root / "sources.json").read_text(encoding="utf-8"))
    codes = [c.upper() for c in args.codes] or [c for c in sources if not c.startswith("_")]
    downloads = open_root / ".downloads"
    failed = []
    for code in codes:
        src = sources[code]
        got = None
        for url in src["urls"]:
            fmt = "usfm" if url.endswith(".zip") else src["format"]
            dest = downloads / code / url.rsplit("/", 1)[-1]
            dest.parent.mkdir(parents=True, exist_ok=True)
            try:
                if not dest.exists() or args.refresh:
                    print(f"{code}: downloading {url}")
                    req = urllib.request.Request(url, headers={"User-Agent": "projector-bible-fetch/0.1"})
                    with urllib.request.urlopen(req, timeout=60) as r:
                        dest.write_bytes(r.read())
                got = (dest, fmt, url)
                break
            except OSError as exc:
                print(f"{code}: {url} failed: {exc}", file=sys.stderr)
        if not got:
            failed.append(code)
            continue
        dest, fmt, url = got
        meta = PackMeta.from_dict(
            {
                "code": code,
                "redistributable": src["license"] == "public-domain",
                "source_url": url,
                **{k: v for k, v in src.items() if k not in ("urls", "format")},
            }
        )
        report = ImportReport()
        verses = IMPORTERS[fmt](dest, report)
        meta.joined_verses = sorted(set(report.joined))
        root = open_root if meta.redistributable else DEFAULT_ROOTS[1]
        meta = write_pack(root / code, meta, verses)
        print(f"{code}: {meta.verse_count} verses -> {root / code}  ({report.summary()})")
    if failed:
        print(f"could not fetch: {', '.join(failed)}", file=sys.stderr)
    return 1 if failed else 0


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="python -m projector.bible")
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("import", help="import a translation into a pack")
    p.add_argument("format", choices=sorted(IMPORTERS))
    p.add_argument("source")
    p.add_argument("--meta", required=True, help="JSON file with the pack metadata")
    p.add_argument("--out", help="pack root (default: data/bibles or data/bibles-licensed)")
    p.set_defaults(fn=cmd_import)
    sub.add_parser("list").set_defaults(fn=cmd_list)
    p = sub.add_parser("show")
    p.add_argument("ref")
    p.add_argument("-t", "--translation")
    p.set_defaults(fn=cmd_show)
    p = sub.add_parser("compare")
    p.add_argument("translation")
    p.add_argument("--against")
    p.set_defaults(fn=cmd_compare)
    p = sub.add_parser("bench")
    p.add_argument("-n", type=int, default=20000)
    p.set_defaults(fn=cmd_bench)
    p = sub.add_parser("fetch", help="download and import the free translations listed in data/bibles/sources.json")
    p.add_argument("codes", nargs="*")
    p.add_argument("--refresh", action="store_true", help="download again even if cached")
    p.set_defaults(fn=cmd_fetch)
    args = ap.parse_args(argv)
    return args.fn(args)


if __name__ == "__main__":
    raise SystemExit(main())
