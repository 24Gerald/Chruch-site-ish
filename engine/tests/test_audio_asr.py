import importlib.util
import json
import shutil
import subprocess

import numpy as np
import pytest

from projector.asr.base import TranscriptUpdate, Word
from projector.asr.biasing import BookNameCorrector, bias_prompt, keyterms
from projector.asr.deepgram import build_url, parse_message
from projector.asr.streaming import LocalAgreementStreamer
from projector.asr.wer import normalize_for_wer, wer
from projector.audio import FRAME_SAMPLES, SAMPLE_RATE, ArraySource, rms_dbfs, resample
from projector.pipeline import Pipeline
from projector.vad import EnergyVAD, SpeechGate


def tone_clip(spans, total_s, sr=SAMPLE_RATE):
    """Noise floor with loud 'speech' bursts in the given (start, end) spans."""
    rng = np.random.default_rng(0)
    x = rng.normal(0, 0.001, int(total_s * sr)).astype(np.float32)
    for a, b in spans:
        t = np.arange(int(a * sr), int(b * sr))
        x[t] += 0.3 * np.sin(2 * np.pi * 220 * t / sr) * (1 + 0.5 * np.sin(2 * np.pi * 4 * t / sr))
    return x


class ScriptedBackend:
    """Pretends to be Whisper: returns the scripted words that fall inside the buffer.

    ``wobble`` changes the last word of each pass, like a real recogniser that isn't
    sure yet about the word still being spoken.
    """

    name = "scripted"

    def __init__(self, words, wobble=True):
        self.words = words
        self.wobble = wobble
        self.streamer = None
        self.calls = 0

    def transcribe(self, audio, prompt=None, hotwords=None):
        self.calls += 1
        t0 = self.streamer.buffer_t0
        t1 = t0 + len(audio) / SAMPLE_RATE
        out = [Word(w.start - t0, w.end - t0, w.text) for w in self.words if w.start >= t0 - 0.01 and w.end <= t1]
        # unsure only about a word still being spoken (no audio after it yet)
        if self.wobble and out and out[-1].end + t0 > t1 - 0.3:
            out[-1] = Word(out[-1].start, out[-1].end, out[-1].text + f"~{self.calls}")
        return out


def script(text, start, per_word=0.4):
    return [Word(start + i * per_word, start + (i + 1) * per_word - 0.05, " " + w) for i, w in enumerate(text.split())]


# ------------------------------------------------------------------ audio / vad
def test_framing_and_levels():
    frames = list(ArraySource(np.ones(1000, dtype=np.float32) * 0.5).frames())
    assert len(frames) == 2 and all(len(f.samples) == FRAME_SAMPLES for f in frames)
    assert frames[1].t == pytest.approx(FRAME_SAMPLES / SAMPLE_RATE)
    assert rms_dbfs(np.ones(100) * 0.5) == pytest.approx(-6.02, abs=0.01)
    assert len(resample(np.zeros(48000, dtype=np.float32), 48000)) == 16000


def test_energy_gate_finds_bursts():
    clip = tone_clip([(1.0, 2.5), (4.0, 5.0)], 6.5)
    gate = SpeechGate(EnergyVAD(), end_silence_s=0.5)
    events = []
    for f in ArraySource(clip).frames():
        g = gate.push(f)
        if g.event:
            events.append((g.event, round(f.t, 1)))
    assert [e for e, _ in events] == ["start", "end", "start", "end"]
    assert abs(events[0][1] - 1.0) < 0.3 and abs(events[2][1] - 4.0) < 0.3


# ------------------------------------------------------------------ streaming
def test_local_agreement_commits_stable_words_and_flushes():
    words = script("turn with me to John 3:16 for God so loved the world", 1.0)
    be = ScriptedBackend(words)
    st = LocalAgreementStreamer(be, step_s=0.5)
    be.streamer = st
    pipe = Pipeline(st, vad=EnergyVAD(), end_silence_s=0.5)
    ups = list(pipe.run(ArraySource(tone_clip([(1.0, 6.0)], 8.0)).frames()))
    finals = [u for u in ups if u.kind == "final"]
    text = " ".join(u.text for u in finals)
    assert text == "turn with me to John 3:16 for God so loved the world"  # wobbled guesses never committed
    assert any(u.kind == "partial" and u.words for u in ups)
    # each word is final once, in order
    flat = [w.text.strip() for u in finals for w in u.words]
    assert flat == text.split()
    # finals arrive after the words were said, but not long after
    lat = [u.emitted_at - u.t1 for u in finals]
    assert all(x >= 0 for x in lat) and max(lat) < 2.0


def test_streamer_trims_long_buffers():
    words = script(" ".join(f"w{i}" for i in range(60)), 0.5, per_word=0.4)
    be = ScriptedBackend(words, wobble=False)
    st = LocalAgreementStreamer(be, step_s=0.5, max_buffer_s=5.0, hard_max_buffer_s=8.0)
    be.streamer = st
    pipe = Pipeline(st, vad=EnergyVAD())
    sizes = []
    ups = []
    for u in pipe.run(ArraySource(tone_clip([(0.5, 24.5)], 26.0)).frames()):
        ups.append(u)
        sizes.append(st.buffer_s)
    assert max(sizes) <= 9.0  # buffer kept short even though nobody paused
    assert [w.text for u in ups if u.kind == "final" for w in u.words] == [w.text for w in words]


# ------------------------------------------------------------------ biasing / correction
def test_prompt_and_terms():
    p = bias_prompt(["Pastor Adeyemi"])
    assert "Habakkuk" in p and "John 3:16" in p and "Pastor Adeyemi" in p
    assert len(p.split()) < 150
    assert "Philippians" in keyterms()


@pytest.mark.parametrize(
    "heard,fixed",
    [
        ("turn to Filipians 4:13", "turn to Philippians 4:13"),
        ("open Romance 8 28", "open Romans 8 28"),
        ("Revalation chapter 21", "Revelation chapter 21"),
        ("Deutoronomy 28", "Deuteronomy 28"),
        ("we are at about 5", "we are at about 5"),  # ordinary words untouched
        ("John 3:16", "John 3:16"),
        ("give me 5 minutes", "give me 5 minutes"),
    ],
)
def test_book_name_corrector(heard, fixed):
    assert BookNameCorrector().correct(heard)[0] == fixed


# ------------------------------------------------------------------ deepgram adapter (no network)
def test_deepgram_url_and_message_parsing():
    url = build_url(["Habakkuk", "Philippians"])
    assert "keyterm=Habakkuk" in url and "interim_results=true" in url and "smart_format=true" in url
    msg = {
        "type": "Results", "is_final": True, "speech_final": False,
        "channel": {"alternatives": [{"transcript": "John 3:16", "words": [
            {"word": "john", "punctuated_word": "John", "start": 1.0, "end": 1.3, "confidence": 0.9},
            {"word": "3:16", "punctuated_word": "3:16.", "start": 1.3, "end": 1.9, "confidence": 0.8}]}]},
    }
    u = parse_message(msg, now=2.2, offset=10.0)
    assert isinstance(u, TranscriptUpdate) and u.kind == "final" and u.text == "John 3:16."
    assert u.words[0].start == 11.0
    assert parse_message({"type": "Metadata"}, 0) is None


# ------------------------------------------------------------------ WER
def test_wer_normalises_numbers_and_references():
    assert normalize_for_wer("John 3:16") == ["john", "3", "16"]
    assert normalize_for_wer("psalm one hundred and nineteen") == ["psalm", "119"]
    assert wer("turn to John 3:16", "turn to john three sixteen")[0] == 0
    assert wer("first Corinthians 13", "1st corinthians thirteen")[0] == 0
    assert wer("a b c d", "a x c")[1] == 2


# ------------------------------------------------------------------ silero (bundled model)
@pytest.mark.skipif(not shutil.which("espeak-ng"), reason="espeak-ng not installed")
@pytest.mark.skipif(importlib.util.find_spec("faster_whisper") is None, reason="faster-whisper not installed")
def test_silero_detects_synthetic_speech(tmp_path):
    from projector.audio import load_audio
    from projector.vad import SileroVAD

    wav = tmp_path / "s.wav"
    subprocess.run(["espeak-ng", "-w", str(wav), "Please turn with me to the book of Romans"], check=True)
    speech = load_audio(wav)
    clip = np.concatenate([np.zeros(SAMPLE_RATE, np.float32), speech, np.zeros(SAMPLE_RATE * 2, np.float32)])
    gate = SpeechGate(SileroVAD())
    ev = [(g.event, f.t) for f in ArraySource(clip).frames() if (g := gate.push(f)).event]
    assert ev[0][0] == "start" and 0.8 < ev[0][1] < 1.4
    assert ev[-1][0] == "end"


def test_join_keeps_whisper_pieces_together():
    from projector.asr.base import join_words
    from projector.asr.whisper import split_segment

    ws = [Word(0, 1, " John"), Word(1, 1.2, " 3"), Word(1.2, 1.5, ":16"), Word(1.5, 1.6, ".")]
    assert join_words(ws) == "John 3:16."
    parts = split_segment(" Turn to John 3:16.", 2.0, 4.0)
    assert join_words(parts) == "Turn to John 3:16." and parts[0].start == 2.0 and abs(parts[-1].end - 4.0) < 1e-9


def test_alignment_and_loop_guard():
    from projector.asr.streaming import align_committed, strip_loops

    c = script("good morning church", 0)
    h = script("Good morning, Church. Please turn", 0)
    assert align_committed(c, h) == 3
    assert align_committed([], h) == 0
    # recogniser dropped a word it said before: still lines up
    assert align_committed(script("please turn your bibles", 0), script("please turn bibles with me", 0)) == 3
    loop = script("1 Corinthians 13-4, 1 Corinthians 13-4, 1 Corinthians 13-4, 1 Corinthians 13-4, 1 Corinthians", 0)
    assert [w.text.strip() for w in strip_loops(loop)] == ["1", "Corinthians", "13-4,"]
    for text in ("holy holy holy Lord God almighty", "hallelujah hallelujah hallelujah"):
        assert len(strip_loops(script(text, 0))) == len(text.split())  # real repeats are kept
