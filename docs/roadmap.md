# Roadmap

- [x] **0 Foundations**: repo layout, per-stage latency instrumentation, corpus format + benchmark harness, CI
  - [ ] Collect and label real sermon and worship clips (needs the church; see docs/corpus.md)
- [x] **1 Bible data**: unified schema, versification mapping, translation pack importer, spoken book-name aliases, <1 ms lookup
  - Shipped packs: KJV, WEB, ASV, BSB, MSB (all public domain). Importers: USFM, verse-per-line, VPL
  - [ ] Check the Hebrew numbering table against a real pack when one is needed
- [x] **2 Audio + ASR**: input selection, VAD, streaming local ASR, cloud adapter, book-name biasing, accent testing harness
  - Silero VAD, faster-whisper with local-agreement streaming, Deepgram adapter, book-name prompt + correction, WER by accent; see docs/asr.md
  - [ ] Test live input on the church PC and mixer (not possible in the cloud container)
  - [ ] Test the Deepgram adapter against the real service (needs an API key)
  - [ ] Record and label Nigerian-English sermon clips, then pick the default model
- [x] **3 Reference detection**: parser, chapter context, partial-transcript debounce, confidence / auto rules
  - see docs/detection.md; 11/11 on transcripts, 21/22 on synthetic speech
  - [ ] Tune thresholds on real recordings (what share of calls can safely auto-project)
- [x] **4 Display + OBS**: themes, fullscreen / lower-third, auto-size and paginate, obs-websocket, fallbacks
  - see docs/display.md; live end to end: speech -> screen ~1.6 s on the dev container (display part ~15 ms)
  - [ ] Test with real OBS on the church PC (tested here against a fake obs-websocket server)
  - [ ] Run the browser check (display/tests/smoke.mjs) in CI
- [x] **5 Operator console**: transcript, queue, preview / live, hotkeys, manual search, translation switch, blackout, undo, service log
  - see docs/console.md
- **Milestone A**: Bible MVP in a real service  ← next (guide: docs/church-trial.md, checklist: docs/sunday-checklist.md)
  - [x] Trial kit: Windows scripts (scripts/windows), health check (`projector doctor`), offline models, after-service report, recording with consent + draft corpus items
  - [ ] Install on the church PC (installer or scripts/windows; see docs/install-and-update.md)
  - [ ] Mixer feed into the PC; check `python -m projector.asr devices` and the level meter
  - [ ] First services with auto-projection off; operator uses the queue
  - [ ] Record (with consent) and label clips; tune thresholds from the service logs
- [x] **6 Song library**: schema, importers (OpenLP, EasyWorship, ProPresenter, plain text), CCLI SongSelect, license tracking
  - see docs/songs.md; 12 public-domain hymns; songs in the console and on screen; CCLI usage report
  - [ ] Try the EasyWorship and ProPresenter 6 importers on the church's real files
  - [ ] Apply for CCLI SongSelect API access (partner programme)
- [x] **7 Song recognition + line following**
  - fuzzy lyric matching, song offered in the queue, line follower with repeats / jumps / early advance, operator override; see docs/songs.md
  - [ ] Test on real worship recordings (vocal feed); tune thresholds
  - [ ] Melody tie-breaker for songs whose words are hard to hear (later)
- **Milestone B**: songs in a real service (follow the singing with the operator watching)
- [x] **8 Scripture suggestions**
  - meaning search (bge-small, offline) over verses and 2-4 verse passages + word overlap; suggestions panel, never auto; see docs/suggestions.md
  - [ ] Check the threshold on real sermons; optional small-model re-ranking
- **Milestone C**: suggestions in a real service
- [x] **9 Packaging and hardening**: Windows installer, auto-update, crash recovery
  - per-user Inno Setup installer with its own Python, models, Bibles and suggestion index; `projector update` (sha256-checked, backup + rollback, never during a service); supervisor, saved screen state, input reconnect, keep-awake, rotating logs, `/api/health`; see docs/install-and-update.md
  - [ ] Check the first build-windows run, then try the installer on the church PC
  - [ ] Unplug / replug the real audio interface during a test service
  - [ ] Code-sign the installer (SmartScreen warns about unsigned installers)

Parallel, non-code: license applications for NLT (Tyndale), NKJV (Thomas Nelson), NIV (Biblica), TPT (BroadStreet) or via API.Bible; CCLI SongSelect.

Later: melody tie-breaker for songs, Yoruba / Igbo / Pidgin, multi-campus sync, accounts.
