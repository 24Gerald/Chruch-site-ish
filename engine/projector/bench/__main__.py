"""Benchmark CLI.

    python -m projector.bench validate [--corpus ../corpus]
    python -m projector.bench run --system naive [--kind sermon] [--asr-delay-ms 300] [--json out.json]
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from projector.bench.corpus import CorpusError, load_corpus
from projector.bench.runner import format_report, run_benchmark
from projector.bench.systems import SYSTEMS

DEFAULT_CORPUS = Path(__file__).resolve().parents[3] / "corpus"


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="python -m projector.bench")
    sub = ap.add_subparsers(dest="cmd", required=True)

    v = sub.add_parser("validate", help="check every corpus item against the format")
    v.add_argument("--corpus", type=Path, default=DEFAULT_CORPUS)

    r = sub.add_parser("run", help="replay the corpus through a detector and score it")
    r.add_argument("--corpus", type=Path, default=DEFAULT_CORPUS)
    r.add_argument("--system", default="naive", choices=sorted(SYSTEMS))
    r.add_argument("--kind", choices=["sermon", "worship", "mixed"])
    r.add_argument("--asr-delay-ms", type=float, default=0.0)
    r.add_argument("--window-s", type=float, default=5.0)
    r.add_argument("--json", type=Path, help="also write the full report here")

    args = ap.parse_args(argv)
    try:
        items = load_corpus(args.corpus, kind=getattr(args, "kind", None))
    except CorpusError as exc:
        print(f"corpus errors:\n{exc}", file=sys.stderr)
        return 2

    if args.cmd == "validate":
        n_labels = sum(len(i.labels) for i in items)
        print(f"ok: {len(items)} items, {n_labels} labels in {args.corpus}")
        return 0

    report = run_benchmark(items, args.system, args.asr_delay_ms, args.window_s)
    print(format_report(report))
    if args.json:
        args.json.write_text(json.dumps(report, indent=2), encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
