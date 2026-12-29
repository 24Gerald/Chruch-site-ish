import json
from pathlib import Path

import pytest

from projector.bench.__main__ import DEFAULT_CORPUS, main
from projector.bench.corpus import CorpusError, load_corpus, validate_item_dict
from projector.bench.runner import run_benchmark


def test_repo_corpus_is_valid():
    items = load_corpus(DEFAULT_CORPUS)
    assert {i.kind for i in items} >= {"sermon", "worship"}
    assert all(i.labels for i in items)


def test_validation_catches_bad_items():
    bad = {
        "id": "x",
        "kind": "sermon",
        "transcript": [{"t0": 2, "t1": 1, "text": ""}],
        "events": [{"t": 1, "type": "suggestion", "ref": "John 3", "expect": "auto"}],
    }
    errs = "\n".join(validate_item_dict(bad))
    for needle in ("consent", "t1 < t0", "empty text", "bad ref", "never expect auto"):
        assert needle in errs


def test_duplicate_ids_rejected(tmp_path: Path):
    item = {"id": "dup", "kind": "sermon", "consent": "synthetic", "transcript": [], "events": []}
    for name in ("a", "b"):
        (tmp_path / f"{name}.item.json").write_text(json.dumps(item))
    with pytest.raises(CorpusError, match="duplicate"):
        load_corpus(tmp_path)


def test_naive_baseline_runs_and_is_safe():
    rep = run_benchmark(load_corpus(DEFAULT_CORPUS), "naive", asr_delay_ms=300)
    verse = rep["by_type"]["verse"]
    assert verse["tp"] >= 2 and verse["wrong_auto"] == 0
    assert 300 <= verse["latency_ms"]["p50"] < 400
    assert rep["pipeline_latency"]["traces"] >= 2


def test_cli(tmp_path, capsys):
    out = tmp_path / "r.json"
    assert main(["validate"]) == 0
    assert main(["run", "--system", "naive", "--json", str(out)]) == 0
    assert json.loads(out.read_text())["system"] == "naive"
    assert "verse" in capsys.readouterr().out


def test_parser_quality_gate():
    """The reference detector must not get worse on the sample sermons (transcript mode)."""
    rep = run_benchmark(load_corpus(DEFAULT_CORPUS, kind="sermon"), "parser", asr_delay_ms=300)
    v = rep["by_type"]["verse"]
    assert v["recall"] == 1.0 and v["precision"] == 1.0, rep["misses"] + rep["false_alarms"]
    assert v["wrong_auto"] == 0 and v["unsafe_auto"] == 0 and v["wrong_translation"] == 0


def test_song_quality_gate():
    """Song recognition and following must not get worse on the sample worship items."""
    rep = run_benchmark(load_corpus(DEFAULT_CORPUS, kind="worship"), "songs")
    song, line = rep["by_type"]["song"], rep["by_type"]["song_line"]
    assert song["recall"] == 1.0 and song["precision"] == 1.0, rep["misses"] + rep["false_alarms"]
    assert line["recall"] == 1.0, rep["misses"]
    assert line["fp"] <= 2  # only the early moves before an unannounced repeat


def test_suggestion_quality_gate():
    """Scripture suggestions must not get worse on the sample sermons (needs the meaning index)."""
    from projector.bench.systems import make_suggester

    if make_suggester().vectors is None:
        pytest.skip("meaning search not available (pip install fastembed; python -m projector.suggest build)")
    rep = run_benchmark(load_corpus(DEFAULT_CORPUS, kind="sermon"), "all")
    s, v = rep["by_type"]["suggestion"], rep["by_type"]["verse"]
    assert s["tp"] >= 10 and s["fp"] == 0 and s["unsafe_auto"] == 0, rep["misses"] + rep["false_alarms"]
    assert v["recall"] == 1.0 and v["fp"] == 0
