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
    r.add_argument("--audio", action="store_true", help="use the items' audio through real ASR instead of their transcripts")
    r.add_argument("--engine", default="whisper", choices=["whisper", "deepgram"])
    r.add_argument("--model", default="base.en")
    r.add_argument("--fixed-decode-ms", type=float, help="audio runs: assume every decode takes this long, so runs are repeatable")

    dr = sub.add_parser("draft", help="turn a recorded service (python -m projector live --record) into a corpus item to correct")
    dr.add_argument("session", type=Path, help="folder in data/recordings/")
    dr.add_argument("--corpus", type=Path, default=DEFAULT_CORPUS)
    dr.add_argument("--kind-of", default="sermon", choices=["sermon", "worship", "mixed"])
    dr.add_argument("--accent", default="nigerian-english")

    sy = sub.add_parser("synth", help="make synthetic speech audio for the corpus items with espeak-ng (for testing only)")
    sy.add_argument("--corpus", type=Path, default=DEFAULT_CORPUS)
    sy.add_argument("--voices", default="en-us,en-gb,en-029")
    sy.add_argument("--speed", type=int, default=165)

    args = ap.parse_args(argv)
    try:
        items = load_corpus(args.corpus, kind=getattr(args, "kind", None))
    except CorpusError as exc:
        print(f"corpus errors:\n{exc}", file=sys.stderr)
        return 2

    if args.cmd == "validate":
        from projector.bench.corpus import DRAFTS

        n_labels = sum(len(i.labels) for i in items)
        print(f"ok: {len(items)} items, {n_labels} labels in {args.corpus}")
        for d in DRAFTS:
            print(f"draft (not scored until checked): {d}")
        return 0

    if args.cmd == "draft":
        from projector.bench.draft import make_draft

        path = make_draft(args.session, args.corpus, kind=args.kind_of, accent=args.accent)
        print(f"wrote {path}\nNext: listen to the audio, correct the transcript and the events, fill in 'consent' if needed, then delete the line \"draft\": true.")
        return 0

    if args.cmd == "synth":
        from projector.bench.synth import synthesize

        for path in synthesize([i for i in items if "@" not in i.id], args.corpus, args.voices.split(","), args.speed):
            print(f"wrote {path}")
        return 0

    make = None
    if args.audio:
        from projector.asr.factory import make_recognizer

        model, engine = args.model, args.engine
        _shared: list[object] = []

        def make():  # load the model once, fresh streaming state per item
            if engine == "whisper" and _shared:
                from projector.asr.biasing import bias_prompt
                from projector.asr.streaming import LocalAgreementStreamer

                return LocalAgreementStreamer(_shared[0], prompt=bias_prompt())  # type: ignore[arg-type]
            rec = make_recognizer(engine, model)
            if engine == "whisper":
                _shared.append(rec.backend)
            return rec

    fixed = args.fixed_decode_ms / 1000 if getattr(args, "fixed_decode_ms", None) else None
    report = run_benchmark(items, args.system, args.asr_delay_ms, args.window_s, make_recognizer=make, fixed_decode_s=fixed)
    print(format_report(report))
    if args.json:
        args.json.write_text(json.dumps(report, indent=2), encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
