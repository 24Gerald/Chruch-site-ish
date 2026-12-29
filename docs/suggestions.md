# Scripture suggestions

When the preacher alludes to scripture without naming it ("like the young man who came to his senses and went home to his father…"), the engine suggests the passage in the console's **Suggestions** panel. **Suggestions are never put on screen by themselves.** The operator clicks Preview or Live, or ✕ to dismiss.

## How it works

Every few seconds, the newest sermon words (plus a little context) are compared with every verse and with every passage of 2–4 verses:

* **By meaning:** a small sentence-embedding model (`BAAI/bge-small-en-v1.5`, ~65 MB, runs offline through onnxruntime) turns the words and each verse into vectors. Close vectors mean similar meaning, even with completely different wording. The index uses the **BSB** (modern English, close to how people paraphrase). KJV-style quotations match too, because the meaning is the same.
* **By shared rare words:** a word-overlap score over KJV, BSB and WEB catches exact phrases, names and verses read word for word. If the meaning index isn't built, this is used alone (weaker).

A match must clear a threshold, so announcements and small talk don't produce suggestions. The same passage isn't suggested twice within five minutes. A verse that was called by name, or is already on screen, isn't suggested. A verse being read nearly word for word gets a **being read** badge. That's how a reading from a translation we don't have (NIV, NLT…) is recognised through the free ones.

Suggestions are only made while **Listen for verses** is on (so not during worship), and can be switched off in the panel.

## Setup

```bash
cd engine
pip install -e ".[suggest]"
python -m projector.suggest build        # once: embeds all ~31,000 verses (minutes on a normal PC; ~25 min on a slow one)
python -m projector.suggest try "those who wait on the Lord will renew their strength"
```

`scripts/windows/1 - setup (once).bat` does both. The index is saved in `data/embeddings/` (about 24 MB, not committed). `python -m projector doctor` says whether it's ready.

![Suggestions panel during a sermon](images/console-suggestions.jpg)

## How well it does (synthetic sermons only)

Measured on `corpus/samples/sermon-synthetic-03`: ten allusions and paraphrases (the prodigal son retold, Isaiah 40:31 and Philippians 4:6–7 in modern words, Peter on the water, David's five stones…), between announcements that must not trigger anything. Plus the two other sample sermons, which call verses by name.

| | Allusions suggested | Wrong suggestions |
|---|---|---|
| hand transcripts (3 sermons, 11 allusions) | 10 of 11 | 0 |
| synthetic speech through Whisper (2 voices, 20 allusions) | 18 of 20 | 0 |
| live, in real time, with the console | 10 of 10 | 0 (nothing put on screen by itself) |

The miss is the first sentence of the prodigal-son passage. Its best match scored just under the bar, but the next sentence brought up Luke 15:20. Verse calls by name are unaffected (11 of 11). On this development container one check takes ~100 ms; it runs on its own thread, so it never delays speech recognition.

The threshold (0.95 with the meaning index) was set from these synthetic sermons. Allusions scored ≥ 0.95, announcements and small talk ≤ 0.90. Real sermons will need a check: use the after-service report's counts of suggestions offered / put up / dismissed.

## Later

* A small language model to re-rank the top few candidates ("is this sentence really about the prodigal son?") would cut false suggestions further. It's not included yet, to stay offline and light.
* Tuning the threshold on the church's real sermons: the after-service report counts suggestions offered, put up and dismissed.
