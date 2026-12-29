# Scripture reference detection

Code: `engine/projector/detect/` (`tokens.py`, `parser.py`, `detector.py`). Benchmark it with
`python -m projector.bench run --system parser` (transcripts) or add `--audio --fixed-decode-ms 900` (speech through Whisper, repeatable).

## What it understands

| Said / written by the recogniser | Reference |
|---|---|
| John 3:16 · John 3.16 · John 3-16 · John three sixteen | JHN.3.16 |
| Romans chapter 8 verse 28 · Romans 8, verse 28 | ROM.8.28 |
| 1 Corinthians 13:4-7 · 13-4-7 · first Corinthians thirteen four through seven | 1CO.13.4-7 |
| John 3:16 and 17 · verses 4 to 7 · Psalm 91 from verse 1 to verse 4 | ranges |
| John 3:16 and 1 John 4:8 | two references |
| Romans 8:38 to 9:2 | across chapters |
| Psalm 23 | whole chapter (never auto-projected) |
| Psalm one hundred and nineteen verse one oh five | PSA.119.105 |
| Jude 3 · Jude 1:3 · Philemon verse 6 | one-chapter books |
| verse 31 [of that same chapter] · chapter 12 verse 1 · the next verse | from the current book and chapter |
| verse 9 of John 3 | book after the verse |
| … in the King James · read it in the NIV | translation (attached to the reference just called, and kept for the rest of the sermon) |

Every chapter and verse is checked against the installed Bibles: "John 22" is ignored, "John 3:99" falls back to the chapter with low confidence, and "Psalm 23:1-99" is trimmed to 1–6.

Not triggered by ordinary speech such as "Mark my words", "I gave him 5 thousand", "John and Mary", "the second verse of the song" or "a web of lies". Names that are also books (John, Mark, James, Job, Acts…) need a number, and count as less certain without a verse.

## When it acts

Speech-to-text delivers text a few words at a time, so "John 3" may still become "John 3:16-18". A reference is acted on when:

* a word follows that can't continue it (not "verse", "to", "from", a number…), or
* a sentence ends **and more words follow**. Whisper ends every guess with a full stop, even mid-sentence, so a full stop at the very end doesn't count. Or
* the speaker pauses, or
* it has a verse and two recognition passes in a row agree on it (so we don't wait for the next word).

Later text can **extend** an earlier pick ("Psalm 91" → "Psalm 91:1" → "Psalm 91:1-4"; adding a translation). The display gets an update marked as replacing the old one. A pick made from unsettled text can be **corrected** once the text settles. Settled picks are never changed in any other way, and never downgraded (Hebrews 11:6 does not become Hebrews 11).

"verse 5" said *before* a chapter was named is never read against that later chapter. Context expires after 10 minutes without a reference.

## Auto or queue

Each candidate gets a confidence:

| | Base |
|---|---|
| book + chapter + verse with ":" / "-" / "verse" | 0.90 |
| book + two bare numbers ("John three sixteen") | 0.85 |
| "verse 31" from context | 0.75 |
| "the next verse" | 0.65 |
| book + chapter only | 0.60 |

Adjustments: +0.05 for a cue word just before ("turn to", "open", "read", "says"…), −0.05 / −0.2 for a book name that is also a common name (with / without a verse), −0.03 if from unsettled text, −0.1 if the book name was auto-corrected from a near miss, low confidence if the verse doesn't exist.

**auto** (straight to the screen) needs ≥ 0.85 *and* a verse. Anything from 0.4 to 0.85, and every whole chapter, goes to the operator's **queue**. Below 0.4 is dropped. Both thresholds are settings, so a church can choose to have nothing auto-projected at all.

## Results so far (synthetic material only)

* Hand-written transcripts, 2 sermons: **11 of 11** verse calls, 0 false alarms, translation calls correct.
* The same sermons as robotic espeak-ng speech through Whisper base.en (2 voices, 22 calls): **21 of 22**, with 1 wrong auto-projection. Whisper turned "thirteen four through seven" into "13 verse 7".
* Median time from the words to the pick: ~1.5 s on the 4-core development container. This is mostly how quickly speech-to-text delivers words (see docs/asr.md). A GPU or the cloud recogniser should bring it close to the 0.4–0.8 s target.

Real recordings of the church's preachers are needed before these numbers mean anything for Sunday.
