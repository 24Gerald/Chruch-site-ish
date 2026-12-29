"""After-service report from the service log.

    python -m projector report                         # today's log
    python -m projector report data/logs/service-2027-01-10.jsonl [more logs ...]

Answers the questions a trial has to settle:

* Auto picks: how many went up, and how many the operator corrected within 15 s
  (undo, clear, or a different slide), which is a sign the pick was wrong.
* Queue: of the picks that waited for the operator, how many were taken, dismissed or ignored.
* With auto-projection OFF: of the picks the engine *would* have shown by itself, how many
  the operator then took as they were. This is the main number for deciding to switch auto on.
* Misses: verses the operator put up by hand that the engine hadn't offered in the previous minute.
"""

from __future__ import annotations

import json
from datetime import datetime
from pathlib import Path

CORRECTION_S = 15
MISS_WINDOW_S = 60


def load(paths: list[Path]) -> list[dict]:
    out = []
    for p in paths:
        for line in p.read_text(encoding="utf-8").splitlines():
            if line.strip():
                e = json.loads(line)
                e["_t"] = datetime.fromisoformat(e["time"])
                out.append(e)
    return sorted(out, key=lambda e: e["_t"])


def analyse(entries: list[dict]) -> dict:
    autos = [i for i, e in enumerate(entries) if e["action"] == "show" and e.get("source") == "auto"]
    corrected = []
    for i in autos:
        t = entries[i]["_t"]
        for e in entries[i + 1 :]:
            if (e["_t"] - t).total_seconds() > CORRECTION_S:
                break
            if e["action"] == "show" and e.get("source") == "auto":
                break  # the engine moved on by itself: not a correction
            if e["action"] in ("undo", "clear") or (e["action"] == "show" and e.get("ref") != entries[i].get("ref")):
                corrected.append(entries[i])
                break

    superseded = {e["qid"] for e in entries if e["action"] == "superseded" and e.get("qid")}  # replaced by a longer / corrected pick
    queued = {e["qid"]: e for e in entries if e["action"] == "queued" and "qid" in e and e["qid"] not in superseded}
    taken = {e["qid"] for e in entries if e["action"] == "show" and e.get("source") == "queue" and e.get("qid")}
    dismissed = {e["qid"] for e in entries if e["action"] == "dismissed" and e.get("qid")}
    ignored = set(queued) - taken - dismissed
    would = [q for q in queued.values() if q.get("would_auto")]
    would_taken = [q for q in would if q["qid"] in taken]

    offered: list[tuple[datetime, str]] = [(e["_t"], e.get("ref", "")) for e in entries if e["action"] in ("queued",) or (e["action"] == "show" and e.get("source") == "auto")]
    manual = [e for e in entries if e["action"] == "show" and e.get("source") == "operator" and e.get("ref")]
    missed = [e for e in manual if not any(r == e["ref"] and 0 <= (e["_t"] - t).total_seconds() <= MISS_WINDOW_S for t, r in offered)]
    usage: dict[str, dict] = {}
    for e in entries:
        if e["action"] == "show" and e.get("kind") == "song" and e.get("ref"):
            u = usage.setdefault(e["ref"], {"title": e.get("title", ""), "ccli": e.get("ccli") or "", "shown": 0, "dates": set()})
            u["shown"] += 1
            u["dates"].add(e["time"][:10])
    sugg = {e["sid"] for e in entries if e["action"] == "suggested" and e.get("sid")}
    sugg_dismissed = {e["sid"] for e in entries if e["action"] == "suggestion dismissed" and e.get("sid")}
    sugg_taken = sum(1 for e in entries if e["action"] == "show" and e.get("source") == "suggestion")
    return {
        "suggestions": {"offered": len(sugg), "taken": sugg_taken, "dismissed": len(sugg_dismissed & sugg)},
        "songs": usage,
        "auto": len(autos),
        "auto_corrected": corrected,
        "queued": len(queued),
        "taken": len(taken & set(queued)),
        "dismissed": len(dismissed & set(queued)),
        "ignored": len(ignored),
        "would_auto": len(would),
        "would_auto_taken": len(would_taken),
        "manual": len(manual),
        "missed": missed,
    }


def _pct(a: int, b: int) -> str:
    return f"{100 * a / b:.0f}%" if b else "-"


def recommendation(r: dict) -> str:
    if r["auto"] >= 10:
        wrong = len(r["auto_corrected"]) / r["auto"]
        if wrong <= 0.03:
            return "Auto-projection is doing well: keep it on."
        if wrong <= 0.1:
            return "Auto-projection is mostly right; look at the corrected picks below before deciding to keep it on."
        return "Too many auto picks were corrected: turn auto-projection off and look at what went wrong."
    if r["would_auto"] >= 10:
        right = r["would_auto_taken"] / r["would_auto"]
        if right >= 0.95:
            return f"With auto off, {_pct(r['would_auto_taken'], r['would_auto'])} of the picks the engine was sure about were taken as they were: it looks safe to try auto-projection."
        return f"Only {_pct(r['would_auto_taken'], r['would_auto'])} of the picks the engine was sure about were taken: keep auto-projection off for now."
    return "Not enough picks yet to judge. Run a few more services (aim for 10+ sure picks) before switching auto-projection on."


def format_report(r: dict) -> str:
    lines = [
        "Service report",
        "",
        f"Put up by the engine itself:   {r['auto']}" + (f"   (corrected by the operator within {CORRECTION_S} s: {len(r['auto_corrected'])})" if r["auto"] else ""),
        f"Waited in the queue:           {r['queued']}   taken {r['taken']} ({_pct(r['taken'], r['queued'])}), dismissed {r['dismissed']}, ignored {r['ignored']}",
    ]
    if r["would_auto"]:
        lines.append(f"  of which the engine was sure: {r['would_auto']}   taken as they were: {r['would_auto_taken']} ({_pct(r['would_auto_taken'], r['would_auto'])})")
    lines.append(f"Put up by hand:                {r['manual']}   (not offered by the engine first: {len(r['missed'])})")
    sg = r.get("suggestions") or {}
    if sg.get("offered"):
        lines.append(f"Scripture suggestions:         {sg['offered']} offered, {sg['taken']} put up, {sg['dismissed']} dismissed")
    if r["auto_corrected"]:
        lines += ["", "Auto picks the operator corrected:"] + [f"  {e['time'][11:]}  {e.get('title', e.get('ref'))}  ({e.get('confidence', '?')})" for e in r["auto_corrected"]]
    if r["missed"]:
        lines += ["", "Verses the engine missed (put up by hand):"] + [f"  {e['time'][11:]}  {e.get('title', e.get('ref'))}" for e in r["missed"]]
    if r["songs"]:
        lines += ["", "Songs used (for CCLI reporting, count each song once per service):"]
        for u in sorted(r["songs"].values(), key=lambda u: u["title"].lower()):
            lines.append(f"  {u['title']:<40} CCLI {u['ccli'] or '-':<10} services {len(u['dates'])}")
    lines += ["", recommendation(r)]
    return "\n".join(lines)


def write_ccli_csv(r: dict, path: Path) -> None:
    import csv

    with path.open("w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(["title", "ccli_song_number", "services", "dates"])
        for u in sorted(r["songs"].values(), key=lambda u: u["title"].lower()):
            w.writerow([u["title"], u["ccli"], len(u["dates"]), " ".join(sorted(u["dates"]))])


def run(paths: list[str], ccli_csv: str | None = None) -> int:
    from projector.console.hub import LOG_DIR

    files = [Path(p) for p in paths] or sorted(LOG_DIR.glob("service-*.jsonl"))[-1:]
    if not files:
        print(f"no service logs in {LOG_DIR}")
        return 1
    print(f"logs: {', '.join(str(f) for f in files)}\n")
    r = analyse(load(files))
    print(format_report(r))
    if ccli_csv:
        write_ccli_csv(r, Path(ccli_csv))
        print(f"\nsong usage written to {ccli_csv}")
    return 0
