# Live projection assistant (working title)

Listens to the church service and puts scripture and song lyrics on the LED screen, fast enough that it feels instant (0.5–2 s after the words).

1. **Verse calls** ("John 3:16", "Romans chapter 8 verse 28", "verse 5", "read it in KJV"): speech-to-text → reference parser → in-memory Bible → screen. Confident calls can go up by themselves.
2. **Songs**: matches the transcribed singing against song lyrics (not audio fingerprinting) and follows along line by line, including repeats and chorus jumps.
3. **Scripture that isn't named** (allusions, paraphrases): meaning-based search over all verses, shown to the operator as **suggestions only**. Never projected automatically.

Output is a local web page (OBS Browser Source, vMix, ProPresenter web element or a fullscreen second monitor) pushed over WebSocket, plus obs-websocket v5 for scene switching.

## Layout

| Folder | What lives there |
|---|---|
| `engine/` | Python engine: audio, ASR, detection, decisions, latency instrumentation, benchmark (`projector` package) |
| `console/` | Operator console web app (docs/console.md) |
| `display/` | Display page for the screen / OBS (Phase 4) |
| `data/` | Bible translation packs and song library (Phases 1 and 6) |
| `corpus/` | Labeled test recordings and transcripts the benchmark scores against |
| `docs/` | Architecture, latency budget, corpus format, roadmap |
| `installer/` | Windows installer (Inno Setup) and release zip build (docs/install-and-update.md) |

## Quick start

```bash
cd engine
python -m pip install -e ".[dev]"
python -m pytest                                  # unit tests
python -m projector.bench validate                # check the corpus
python -m projector.bench run --system parser --asr-delay-ms 300

# listen, detect and put verses on screen (docs/display.md)
python -m pip install -e ".[asr,audio,server,suggest]"
python -m projector.suggest build                 # once: meaning index for scripture suggestions
python -m projector live --file sermon.wav        # console: http://127.0.0.1:8765/console
                                                  # screen:  http://127.0.0.1:8765/display
python -m projector serve                         # console + screen, no listening (run by hand)

# speech recognition only (see docs/asr.md)
python -m projector.asr transcribe sermon.wav
```

`parser` is the real reference detector (docs/detection.md); `naive` is a deliberately weak baseline kept for comparison.

## Status

Phases 0–9 done (foundations, Bible data, audio + speech recognition, verse detection, display + OBS, operator console, song library, song recognition and following, scripture suggestions, Windows installer + updates + crash recovery: [docs/install-and-update.md](docs/install-and-update.md)). Next: Milestone A, a first real service. **Church trial guide: [docs/church-trial.md](docs/church-trial.md)**, Windows scripts in `scripts/windows/` — see [docs/roadmap.md](docs/roadmap.md).
