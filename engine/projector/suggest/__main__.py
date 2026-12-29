"""Scripture suggestions CLI.

    python -m projector.suggest build [--translation BSB]     # build the meaning index (once; minutes)
    python -m projector.suggest try "like the prodigal son, he came to himself and went home"
"""

from __future__ import annotations

import argparse
import time

from projector.bible.store import BibleStore


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="python -m projector.suggest")
    sub = ap.add_subparsers(dest="cmd", required=True)
    b = sub.add_parser("build", help="embed every verse (one-off; a few minutes on a normal PC)")
    b.add_argument("--translation", default="BSB")
    t = sub.add_parser("try", help="show what would be suggested for some words")
    t.add_argument("text")
    t.add_argument("--words-only", action="store_true")
    args = ap.parse_args(argv)
    if args.cmd == "build":
        from projector.suggest.vectors import Embedder, VerseVectors

        store = BibleStore.load_default()
        if not store.has(args.translation):
            print(f"{args.translation} isn't installed")
            return 1
        t0 = time.time()
        vv = VerseVectors.build(store, Embedder(), args.translation, progress=lambda m: print(m, flush=True))
        print(f"saved {vv.save()} ({len(vv.refs)} verses, {time.time() - t0:.0f} s)")
        return 0
    from projector.bench.systems import make_suggester

    sg = make_suggester(lexical_only=args.words_only)
    print("using:", "meaning + word overlap" if sg.vectors is not None else "word overlap only")
    for ref, score, sim, lex in sg.candidates(args.text)[:8]:
        mark = "suggest" if score >= sg.threshold else "       "
        p = sg.store.get(ref, sg.store.resolve(None)[0])
        print(f"{mark} {score:.3f} (meaning {sim:.2f}, words {lex:.2f})  {ref:<14} {p.text[:90]}")
    print(f"({sg.last_query_ms:.0f} ms)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
