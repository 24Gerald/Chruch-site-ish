import pytest

from projector.detect.songs import SongDetector
from projector.songs.importers import parse_text
from projector.songs.library import SongLibrary
from projector.songs.match import align, tokens, word_sim

LIB = list(SongLibrary.load().songs.values())


def run(det, lines, start=0.0, step=4.0):
    out, t = [], start
    for text in lines:
        t += step
        out += [(round(t, 1), e) for e in det.update(text, "final", t)]
    return out


def test_tokens_and_fuzzy_words():
    assert tokens("'Twas grace, that taught my heart!") == ["twas", "grace", "that", "taught", "my", "heart"]
    assert word_sim("wretch", "wrench") > 0.75 and word_sim("grace", "place") >= 0.0 and word_sim("is", "it") == 0.0
    a = align(tokens("so the saved a wrench like me yes"), tokens("that saved a wretch like me"))
    assert a.matched >= 4.5 and a.l_end == 6


def test_identifies_from_garbled_lines_and_not_from_sermon_talk():
    d = SongDetector(LIB, lines_per_slide=2)
    sermon = ["For God so loved the world that he gave his only begotten Son.", "Praise the Lord, somebody shout amen.",
              "We know that all things work together for good.", "Jesus is Lord over every situation."]
    assert not [e for _, e in run(d, sermon) if e.type == "song"]
    evs = run(d, ["blessed a shoreance Jesus is mine", "oh what a foretaste of glory divine"])
    songs = [e for _, e in evs if e.type == "song"]
    assert [e.ref for e in songs] == ["song:blessed-assurance"] and songs[0].mode == "queue"


def test_shared_line_needs_more_evidence():
    a = parse_text("Title: Song A\nLicense: public-domain\n\nVerse 1\nHallelujah praise the Lord forever more\nalpha bravo charlie delta echo\n")
    b = parse_text("Title: Song B\nLicense: public-domain\n\nVerse 1\nHallelujah praise the Lord forever more\nfoxtrot golf hotel india juliet\n")
    d = SongDetector([a, b], lines_per_slide=2)
    assert not [e for _, e in run(d, ["Hallelujah praise the Lord forever more"]) if e.type == "song"]  # both songs: wait
    evs = run(d, ["foxtrot golf hotel india juliet"])
    assert [e.ref for _, e in evs if e.type == "song"] == ["song:song-b"]


def test_follows_repeated_chorus_lines_and_jumps():
    d = SongDetector(LIB, lines_per_slide=2)
    d.set_song("blessed-assurance", 0)
    lines = {n: t for n, _, t in d.song.numbered_lines()}
    pages = []
    for n in [1, 2, 3, 4, 5, 6, 7, 8, 9, 10]:
        for _, e in run(d, [lines[n]]):
            pages.append((n, e.meta["page"], e.meta["predicted"]))
    # chorus lines 5 and 7 are the same words: after line 4 it must go to the chorus' first half (page 2), not page 3
    assert (4, 2, True) in pages and (6, 3, True) in pages and (8, 4, True) in pages
    assert d.page == 5
    # leader jumps back to the chorus instead of finishing verse 2: follows to the next chorus slide
    run(d, [lines[5]])
    assert d.pages[d.page]["label"].startswith("Chorus") and d.page == 6


def test_operator_moves_are_respected():
    d = SongDetector(LIB, lines_per_slide=2)
    d.set_song("amazing-grace", 0)
    lines = {n: t for n, _, t in d.song.numbered_lines()}
    run(d, [lines[1], lines[2]])
    assert d.page == 1
    d.set_page(4)  # operator skipped to verse 3
    run(d, [lines[9]])
    assert d.page == 4  # stays: the words fit where the operator put it


@pytest.mark.parametrize("predict", [True, False])
def test_prediction_can_be_turned_off(predict):
    d = SongDetector(LIB, lines_per_slide=2, predict=predict)
    d.set_song("amazing-grace", 0)
    lines = {n: t for n, _, t in d.song.numbered_lines()}
    run(d, [lines[1], lines[2]])
    assert d.page == (1 if predict else 0)
