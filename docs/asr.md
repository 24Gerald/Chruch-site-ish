# Audio input and speech recognition

## Pipeline

```
input (mixer / mic / file) ─► 16 kHz mono frames (32 ms) ─► VAD (Silero) ─► streaming recogniser ─► partial + final text ─► book-name correction ─► detectors
```

Code: `engine/projector/audio.py`, `vad.py`, `pipeline.py`, `asr/`.

* **Partial** text is the recogniser's current best guess and keeps changing. **Final** text is settled and won't change.
  The reference parser (Phase 3) will act on partials for speed, and confirm on finals.
* Every update is timed against when the words were actually said (`asr_partial` / `asr_final` in the latency report).

## Choosing the input

The cleaner the audio, the better everything works. In order of preference:

1. **Mixer feed of the pastor's mic**: a pre-fader aux send or direct out into a USB audio interface. No room echo, no congregation.
2. **USB mixer channel** (e.g. Behringer X32 / Allen & Heath over USB): pick the pastor's channel with `--channel`.
3. A dedicated mic near the pulpit speaker. Room mics hear the PA, the echo and the congregation; expect more mistakes.

For worship (Phase 7) use the vocal bus or the lead vocal channel, not the main mix with instruments.

```bash
pip install -e ".[asr,audio]"
python -m projector.asr devices                       # list inputs
python -m projector.asr live --device "X32" --channel 0 --partials
python -m projector.asr transcribe sermon.wav --model small.en
```

## Local vs cloud recognition

| | Local (faster-whisper) | Cloud (Deepgram, optional) |
|---|---|---|
| Internet | not needed | required |
| Cost | free | per minute of audio |
| Privacy | audio stays on the PC | service audio is sent to Deepgram |
| Latency | depends on the PC (see below) | typically ~0.3–0.5 s |
| Setup | model download once (~75–480 MB) | API key in `DEEPGRAM_API_KEY` |

Local is the default. Cloud is a setting the church has to choose deliberately, because of privacy.

## Model size and speed

Whisper processes a 30-second window every pass, however short the audio, so each pass costs about the same. The streamer re-reads the audio every 0.5 s, and stretches that interval when the PC is slower, so it never falls behind (`realtime factor` < 1).

Measured in the 4-core cloud container used for development (a mid-range church PC should be similar or faster; an NVIDIA GPU is far faster):

| Model | One pass | Real-time factor | Final text, median delay | WER on synthetic speech |
|---|---|---|---|---|
| tiny.en | ~0.5 s | 0.73 | ~1.2 s | 12–17% |
| base.en | ~0.9 s | 0.78 | ~1.7 s | 9–15% |
| small.en | ~2 s | (not run end to end yet) | | |

Two speed traps found and fixed: Whisper's word-level timestamps become ~10× slower with a prompt, so word times are estimated from sentence times instead; and settled words are found by matching text, not times.

**These numbers come from robotic espeak-ng speech, not from people.** They show the system works end to end; they do not say how accurate it will be with the pastor. Real recordings decide that.

## Steering towards Bible words

* The Whisper prompt lists all 66 book names and a few references written "John 3:16"; this changed "turn your eyeballs" into "turn your Bibles" in testing and makes Whisper write references with digits.
* Deepgram gets the book names as `keyterm`s.
* After recognition, a word just before a number that nearly matches a book name is corrected ("Filipians 4:13" → "Philippians 4:13"). Ordinary words ("about 5", "give me 5 minutes") are left alone.
* Add the pastor's name, the church's name and local terms with `--term` (they go into the prompt / key terms).

## Accent testing (Nigerian English first)

The benchmark reports word error rate per `accent` tag, and how many verse calls survive recognition:

```bash
python -m projector.bench run --audio --model base.en
```

What is needed from the church: short (2–10 min) recordings of different preachers, ideally from the mixer, each with the speaker's consent, a corrected transcript and the verse calls labelled (see `docs/corpus.md`). Tag each with `"accent": "nigerian-english"` (or Yoruba-English, Igbo-English, etc. if that turns out to matter). With those, compare `base.en`, `small.en`, `medium.en` and Deepgram and choose the default.

`python -m projector.bench synth` makes synthetic speech for the sample items; it only tests the plumbing.
