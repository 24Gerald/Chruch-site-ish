"""Church-trial tools: service report, recording, draft corpus items, health check."""

import json
from argparse import Namespace
from pathlib import Path

import numpy as np

from projector.audio import ArraySource, WavRecorder, load_audio
from projector.bench.corpus import DRAFTS, load_corpus
from projector.bench.draft import events, make_draft, sentences
from projector.report import analyse, format_report


def entry(t, action, **kw):
    return {"time": f"2027-01-10T10:{t // 60:02d}:{t % 60:02d}", "action": action, **kw}


def test_report_counts_corrections_queue_and_misses(tmp_path):
    log = [
        entry(0, "show", source="auto", ref="JHN.3.16", title="John 3:16", confidence=0.92),
        entry(60, "show", source="auto", ref="ROM.8.28", title="Romans 8:28", confidence=0.9),
        entry(65, "undo"),  # corrected within 15 s
        entry(66, "show", source="operator", ref="ROM.8.29", title="Romans 8:29"),
        entry(120, "queued", ref="ROM.8.31", qid=1, would_auto=True, confidence=0.9),
        entry(125, "show", source="queue", ref="ROM.8.31", qid=1),
        entry(130, "queued", ref="PSA.23", qid=2, confidence=0.6),
        entry(131, "dismissed", ref="PSA.23", qid=2),
        entry(140, "queued", ref="MRK.5", qid=3, confidence=0.4),
        entry(150, "queued", ref="PSA.91.1", qid=4, would_auto=True, confidence=0.9),
        entry(151, "superseded", ref="PSA.91.1", qid=4, by="PSA.91.1-4"),  # not counted
        entry(200, "show", source="operator", ref="HEB.11.1", title="Hebrews 11:1"),  # engine never offered it
        entry(260, "clear"),
    ]
    p = tmp_path / "service-2027-01-10.jsonl"
    p.write_text("\n".join(json.dumps(e) for e in log))
    from projector.report import load

    r = analyse(load([p]))
    assert r["auto"] == 2 and [e["ref"] for e in r["auto_corrected"]] == ["ROM.8.28"]
    assert (r["queued"], r["taken"], r["dismissed"], r["ignored"]) == (3, 1, 1, 1)
    assert (r["would_auto"], r["would_auto_taken"]) == (1, 1)
    assert r["manual"] == 2 and {e["ref"] for e in r["missed"]} == {"ROM.8.29", "HEB.11.1"}
    text = format_report(r)
    assert "Romans 8:28" in text and "Hebrews 11:1" in text and "Not enough picks" in text


def test_recorder_and_draft_item(tmp_path):
    rec = WavRecorder(tmp_path / "session" / "audio.wav")
    tone = (0.2 * np.sin(np.arange(16000 * 2) / 5)).astype(np.float32)
    frames = list(rec.tee(ArraySource(tone).frames()))
    assert frames and abs(rec.seconds - 2.0) < 0.1
    assert len(load_audio(tmp_path / "session" / "audio.wav")) >= 32000
    s = tmp_path / "session"
    (s / "session.json").write_text(json.dumps({"consent": "Pastor A, 2027-01-10", "started": "2027-01-10T09:30:00", "device": "X32", "model": "base.en"}))
    (s / "transcript.jsonl").write_text("\n".join(json.dumps(r) for r in [
        {"t0": 0.5, "t1": 1.0, "text": "Turn with me"}, {"t0": 1.1, "t1": 2.0, "text": "to John 3:16."}, {"t0": 5.0, "t1": 6.0, "text": "Amen."}]))
    (s / "detections.jsonl").write_text("\n".join(json.dumps(r) for r in [
        {"t": 2.0, "ref": "JHN.3", "mode": "queue", "confidence": 0.6, "heard": "to John 3"},
        {"t": 2.1, "ref": "JHN.3.16", "mode": "auto", "confidence": 0.9, "replaces": "JHN.3", "heard": "to John 3:16"}]))
    corpus = tmp_path / "corpus"
    out = make_draft(s, corpus)
    item = json.loads(out.read_text())
    assert item["draft"] is True and item["consent"] == "Pastor A, 2027-01-10"
    assert [x["text"] for x in item["transcript"]] == ["Turn with me to John 3:16.", "Amen."]
    assert [(e["ref"], e["expect"]) for e in item["events"]] == [("JHN.3.16", "queue")]
    assert (corpus / item["audio"]).exists()
    # drafts are not scored until someone removes "draft"
    assert load_corpus(corpus) == [] and DRAFTS == [out]
    item.pop("draft")
    out.write_text(json.dumps(item))
    assert [i.id for i in load_corpus(corpus)] == [item["id"]]


def test_sentences_and_events_helpers():
    assert sentences([{"t0": 0, "t1": 1, "text": "a"}, {"t0": 3, "t1": 4, "text": "b"}]) == [{"t0": 0, "t1": 1, "text": "a"}, {"t0": 3, "t1": 4, "text": "b"}]
    ev = events([{"t": 1, "ref": "PSA.91.1", "mode": "auto", "confidence": 0.9}, {"t": 2, "ref": "PSA.91.1-4", "mode": "auto", "confidence": 0.9, "replaces": "PSA.91.1"},
                 {"t": 3, "ref": "PSA.91.1-4", "mode": "auto", "confidence": 0.9, "translation": "NIV", "replaces": "PSA.91.1-4"}])
    assert [(e["ref"], e.get("translation")) for e in ev] == [("PSA.91.1-4", "NIV")]


def test_doctor_quick_runs(capsys):
    from projector import doctor

    doctor.RESULTS.clear()
    doctor.run(Namespace(port=0, quick=True, mic=None, channel=None, seconds=1, host_api=None))
    out = capsys.readouterr().out
    assert "Python" in out and "Bibles:" in out and ("READY" in out)
