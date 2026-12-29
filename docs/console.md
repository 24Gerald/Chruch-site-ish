# Operator console

Open `http://127.0.0.1:8765/console` on the operator's screen. It works with live listening (`python -m projector live …`) or without it (`python -m projector serve`) for running slides by hand.

![Console during a service](images/console-live.jpg)

## What's on it

| Area | |
|---|---|
| **Top bar** | listening state and input level, **Auto-project** switch, **Listen for verses** switch, default translation, theme, how many screens are connected |
| **Transcript** | what the engine hears. The grey line is the current guess, which is still changing |
| **Search** | type a reference in any form (`jn 3 16`, `1 cor 13:4-7`, `ps 23`) or words from a verse (`the lord is my shepherd`) |
| **Queue** | references the engine heard but wasn't sure enough to show by itself: whole chapters, "verse 31" from context, unclear speech. Each shows its confidence, the reason, and the words it came from |
| **Suggestions** | passages the sermon alludes to without naming them (docs/suggestions.md), with the verse text: Preview, Live or ✕. Never put on screen by themselves |
| **Preview** | exactly what the screen will show, with the same fitting and pages, before it goes live |
| **Live** | what is on the screens now (red frame), with page, clear, blackout, undo and **Show in** (same verses, another translation). Operator-only notes such as "NIV is not installed - showing KJV" appear underneath |
| **Service log** | every change to the screens: time, who put it up (auto / queue / operator), reference, translation, confidence. Saved to `data/logs/service-YYYY-MM-DD.jsonl`; **export CSV** for records |

## Keyboard

| Key | |
|---|---|
| `1`–`9` | preview queue item N (`Shift`+N: straight to live) |
| `Enter` | preview → live |
| `X` | dismiss the top queue item |
| `/` | search. `Enter` previews the selected result, `Shift+Enter` puts it live, `↑ ↓` choose |
| `←` `→` (`PgUp` `PgDn`) | previous / next page of the live slide (works with most presentation clickers) |
| `Esc` | clear the screen (in a text box: leave the box) |
| `B` | blackout on / off |
| `U` or `Ctrl+Z` | undo: back to the previous slide |
| `A` | auto-projection on / off |
| `D` | listening for verses on / off (the transcript continues) |
| `?` | this list |

## Suggested ways to run it

* **First services:** turn **Auto-project off** (or start with `--no-auto`). Every pick then waits in the queue, and the operator presses `1` then `Enter`. The service log shows how often the engine was right, and when it's safe to turn auto on.
* **During worship:** turn **Listen for verses** off (`D`). "Verse 2" means something else in a song. Song following arrives in Phase 7.
* A pick the operator dismisses or ignores never reaches the screen. A pick that went up wrongly: `U` (undo) or `Esc` (clear).

## Remote control and scripting

Every console action is also an HTTP call, for a Stream Deck, a second operator laptop or scripts:

```bash
curl -X POST localhost:8765/api/command -H 'Content-Type: application/json' -d '{"cmd":"show_ref","ref":"JHN.3.16","translation":"BSB"}'
```

Commands: `show_ref`, `preview_ref`, `show_text`, `go_live`, `show_queue`, `preview_queue`, `dismiss`, `clear_queue`, `clear`, `blackout`, `undo`, `page`, `settings` (`auto`, `detection`, `translation`), `live_in`, `search`, `theme`. With `--token`, send `X-Token` (HTTP) or open `/console?token=…`.

## Checking it

```bash
python -m projector serve &
node console/tests/smoke.mjs http://127.0.0.1:8765
```

The check drives the console with the keyboard: word search, `Enter` to preview, `Enter` to go live (and that one `Enter` never does both), pages, blackout, clear, undo, translation switch, service log.
