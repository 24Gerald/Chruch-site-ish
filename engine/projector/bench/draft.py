"""Turn a recorded service into a draft corpus item.

    python -m projector live --device ... --record --consent "Pastor A. and Pastor B., 2027-01-10"
    python -m projector.bench draft data/recordings/2027-01-10_0930

Writes ``corpus/real/<id>.item.json`` (transcript = what the engine heard, events = what it
detected) and copies the audio to ``corpus/audio/real/<id>.wav`` (never committed). The item is
marked ``"draft": true`` and is not scored until a person has listened, corrected the transcript
and the events (adding the verse calls the engine missed), and removed that line.
"""

from __future__ import annotations

import json
import shutil
from pathlib import Path


def _rows(path: Path) -> list[dict]:
    if not path.exists():
        return []
    return [json.loads(x) for x in path.read_text(encoding="utf-8").splitlines() if x.strip()]


def sentences(finals: list[dict], max_gap_s: float = 1.0) -> list[dict]:
    """Join the engine's word chunks into sentence-sized segments, easier to correct by hand."""
    out: list[dict] = []
    for r in finals:
        text = r["text"].strip()
        if not text:
            continue
        if out and r["t0"] - out[-1]["t1"] <= max_gap_s and not out[-1]["text"].rstrip().endswith((".", "?", "!")):
            out[-1]["t1"] = r["t1"]
            out[-1]["text"] += " " + text
        else:
            out.append({"t0": r["t0"], "t1": r["t1"], "text": text})
    return [{"t0": round(s["t0"], 2), "t1": round(s["t1"], 2), "text": s["text"]} for s in out]


def events(detections: list[dict]) -> list[dict]:
    """One event per reference: a revision ("replaces") updates the earlier one."""
    out: list[dict] = []
    for d in detections:
        prev = next((e for e in reversed(out) if e["ref"] == d.get("replaces")), None) if d.get("replaces") else None
        if prev is not None:
            prev["ref"] = d["ref"]
            if d.get("translation"):
                prev["translation"] = d["translation"]
            continue
        if any(e["ref"] == d["ref"] and abs(e["t"] - d["t"]) < 10 for e in out):
            continue
        e = {
            "t": round(d["t"], 2),
            "type": "verse",
            "ref": d["ref"],
            "expect": "auto" if d["mode"] == "auto" else "queue",
            "note": f"DRAFT (engine, confidence {d['confidence']}): heard \"{d.get('heard', '')[-80:]}\"",
        }
        if d.get("translation"):
            e["translation"] = d["translation"]
        out.append(e)
    return out


def make_draft(session: Path, corpus_root: Path, kind: str = "sermon", accent: str = "nigerian-english") -> Path:
    session = Path(session)
    info = json.loads((session / "session.json").read_text(encoding="utf-8"))
    item_id = f"real-{session.name}"
    audio_dst = corpus_root / "audio" / "real" / f"{item_id}.wav"
    audio_dst.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(session / "audio.wav", audio_dst)
    item = {
        "draft": True,
        "id": item_id,
        "kind": kind,
        "source": f"recorded service {info.get('started', '')}, input {info.get('device', '')}, model {info.get('model', '')}",
        "consent": info.get("consent", ""),
        "audio": f"audio/real/{item_id}.wav",
        "tags": {"accent": accent, "input": str(info.get("device", ""))},
        "transcript": sentences(_rows(session / "transcript.jsonl")),
        "events": events(_rows(session / "detections.jsonl")),
    }
    out = corpus_root / "real" / f"{item_id}.item.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(item, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    return out
