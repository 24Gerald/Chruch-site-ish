# Test corpus

The corpus is how we know whether a change made things better or worse. Every detector is scored against it with `python -m projector.bench run`.

## What to collect

* **Sermons**: real services, ideally the mixer feed *and* a room mic, with a range of preachers, accents (Nigerian English especially), speeds, and the ways people call verses (digits, number words, "first Corinthians", "verse 5", "verses 4 through 7", "in the King James").
* **Worship**: the vocal feed from the mixer if possible, with songs from the library, including repeats, chorus jumps, ad-libs and key changes.
* Short clips (2–10 minutes) are easier to label than whole services.

## Consent and privacy

Only add recordings that the speakers and the church have agreed may be used for testing. Record who agreed in the `consent` field. **Audio files are not committed to git** (`corpus/audio/` is ignored); keep them in the church's private storage and share them separately. Transcripts and labels can be committed.

## Item format

One JSON file per clip, named `*.item.json`, anywhere under `corpus/`:

```json
{
  "id": "unique-id",
  "kind": "sermon | worship | mixed",
  "source": "where it came from",
  "consent": "who agreed, or 'synthetic'",
  "audio": "audio/2027-01-10-main.wav (relative to corpus/, optional)",
  "tags": {"accent": "nigerian-english", "mic": "mixer"},
  "transcript": [{"t0": 0.0, "t1": 4.2, "text": "turn with me to John 3:16"}],
  "events": [{"t": 4.2, "type": "verse", "ref": "JHN.3.16", "expect": "auto", "translation": "KJV", "note": "why it is interesting"}]
}
```

* `t` (seconds) is the moment the words that identify the event **end**. Latency is measured from there.
* `type`: `verse`, `song` (song identified), `song_line` (the slide should move to the slide starting at this line; labels assume **2-line slides**, line numbers count each section once in written order), `suggestion` (unnamed scripture).
* `expect`: `auto` (fine to project by itself), `queue` (should be offered, operator confirms) or `suggest`. Suggestions may never be `auto`.
* `translation`: set it when the preacher asks for a specific translation.
* The transcript is a human-corrected transcript. Until Phase 2 the benchmark replays it instead of audio, which tests detection on its own; with audio the same labels also test ASR.

## Scoring

A label is matched by an event of the same type and reference, emitted from 2.5 s before to 5 s after the label (labels from synthetic audio are only estimated within the sentence) (`--window-s`). Reported per type: precision, recall, F1, latency p50/p90, and the safety counters `wrong_auto` (wrong thing went on screen by itself — the most important number to keep at 0), `unsafe_auto`, `missed_auto` and `wrong_translation`.

The two items in `corpus/samples/` are synthetic and exist to exercise the harness. Replace them with real labeled clips as soon as possible.
