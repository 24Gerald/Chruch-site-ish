from projector.bench.corpus import Label
from projector.bench.score import aggregate, match_item
from projector.events import DetectedEvent


def test_match_counts_tp_fp_fn_and_latency():
    labels = [Label(10.0, "verse", "JHN.3.16", "auto"), Label(20.0, "verse", "ROM.8.28")]
    det = [
        DetectedEvent(10.5, "verse", "jhn.3.16", mode="auto"),
        DetectedEvent(30.0, "verse", "ROM.8.28"),  # too late: outside 5 s window
        DetectedEvent(12.0, "verse", "GEN.1.1", mode="auto"),  # wrong thing on screen
    ]
    r = aggregate([match_item("x", labels, det)])["by_type"]["verse"]
    assert (r["tp"], r["fp"], r["fn"]) == (1, 2, 1)
    assert r["precision"] == 0.3333 and r["recall"] == 0.5
    assert r["latency_ms"]["p50"] == 500
    assert r["wrong_auto"] == 1


def test_each_detection_matches_one_label_only():
    labels = [Label(10.0, "verse", "JHN.3.16"), Label(11.0, "verse", "JHN.3.16")]
    det = [DetectedEvent(11.5, "verse", "JHN.3.16")]
    r = aggregate([match_item("x", labels, det)])["by_type"]["verse"]
    assert (r["tp"], r["fn"]) == (1, 1)


def test_safety_counters():
    labels = [
        Label(5.0, "suggestion", "LUK.15.17-20", "suggest"),
        Label(9.0, "verse", "PSA.23.1", "auto", translation="KJV"),
    ]
    det = [
        DetectedEvent(6.0, "suggestion", "LUK.15.17-20", mode="auto"),
        DetectedEvent(9.4, "verse", "PSA.23.1", mode="queue", translation="WEB"),
    ]
    rep = aggregate([match_item("x", labels, det)])["by_type"]
    assert rep["suggestion"]["unsafe_auto"] == 1
    assert rep["verse"]["missed_auto"] == 1
    assert rep["verse"]["wrong_translation"] == 1
