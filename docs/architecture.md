# Architecture

```
 mixer / mic ──► audio capture ──► VAD ──► streaming ASR ──┬─► reference parser ──► Bible lookup ─┐
                                                           ├─► lyric matcher + line follower ────┼─► decide ──► display WebSocket ──► display page (OBS / vMix / monitor)
                                                           └─► sermon window ► embeddings ► vector search ► suggestions panel (operator clicks)
                                                                                                           └─► operator console (preview / live / queue / undo)
```

* **Engine** (Python): everything up to `decide`. Offline-first (faster-whisper); a cloud ASR adapter (e.g. Deepgram) is optional.
* **Display page**: a plain web page that renders what it is told over a local WebSocket. Any tool that can show a web page can use it.
* **Operator console**: web app on the same local server. The operator can always override, blackout and undo.
* **Decide rules**: explicit, high-confidence verse calls may auto-project; songs auto-advance once identified; suggestions **never** auto-project.

## Event and reference format

Defined in `engine/projector/events.py`.

* Verses: USFM book code + chapter + verse(s): `JHN.3.16`, `ROM.8.28-30`, `PSA.23` (whole chapter).
* Songs: `song:<library-id>`, a line: `song:amazing-grace#3`.

## Latency budget

Every utterance that may reach the screen gets a trace (`engine/projector/latency.py`). The origin is **when the words ended in the audio**; each stage marks when it finishes. Budgets are per stage, measured from the previous mark:

| Stage | Budget (ms) | Notes |
|---|---|---|
| audio_capture | 30 | buffer size on the input device |
| vad | 50 | |
| asr_partial | 350 | first partial that contains the reference |
| asr_final | 600 | not on the critical path if we act on partials |
| detect | 5 | parser / matcher |
| lookup | 1 | in-memory |
| decide | 2 | |
| display_push | 5 | WebSocket write |
| display_ack | 50 | page confirms render |
| **end to end** | **800** | target 400–800 ms for explicit verse calls |

The budgets are starting points; tighten them once real numbers come in (Phases 2–4). `Trace.over_budget()` reports which stage blew its budget; `LatencyRecorder` can append every trace to a JSONL log during a live service for later review.
