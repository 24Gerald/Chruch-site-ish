import json

import pytest

from projector.latency import LatencyRecorder, Stage, Trace, percentile


def ms(x):
    return int(x * 1e6)


def test_stage_durations_are_measured_from_previous_mark():
    t = Trace("a", origin_ns=0)
    t.mark(Stage.ASR_FINAL, at_ns=ms(300))
    t.mark(Stage.DETECT, at_ns=ms(302))
    t.mark(Stage.DISPLAY_PUSH, at_ns=ms(305))
    assert t.stage_ms() == {Stage.ASR_FINAL: 300, Stage.DETECT: 2, Stage.DISPLAY_PUSH: 3}
    assert t.total_ms() == 305


def test_first_mark_wins_and_over_budget():
    t = Trace("a", origin_ns=0)
    t.mark(Stage.DETECT, at_ns=ms(10))
    t.mark(Stage.DETECT, at_ns=ms(99))
    assert t.since_origin_ms()[Stage.DETECT] == 10
    assert t.over_budget() == [Stage.DETECT]  # 10 ms > 5 ms budget


def test_span_marks_even_on_error():
    t = Trace("a", origin_ns=0)
    with pytest.raises(RuntimeError):
        with t.span(Stage.DETECT):
            raise RuntimeError
    assert Stage.DETECT in t.marks


def test_percentile():
    assert percentile([5], 90) == 5
    assert percentile([1, 2, 3, 4], 50) == 2.5
    assert percentile(list(range(101)), 90) == 90


def test_recorder_summary_and_jsonl(tmp_path):
    log = tmp_path / "lat.jsonl"
    rec = LatencyRecorder(log_path=log)
    for i, total in enumerate([400, 600, 900]):
        t = rec.start(str(i), origin_ns=0)
        t.mark(Stage.ASR_FINAL, at_ns=ms(total - 5))
        t.mark(Stage.DISPLAY_PUSH, at_ns=ms(total))
        rec.finish(t)
    s = rec.summary()
    assert s["traces"] == 3
    assert s["end_to_end_ms"]["p50"] == 600
    assert s["over_target"] == 1
    lines = [json.loads(x) for x in log.read_text().splitlines()]
    assert [x["total_ms"] for x in lines] == [400, 600, 900]
