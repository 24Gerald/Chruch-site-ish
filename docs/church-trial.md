# Church trial (Milestone A)

Goal: run the Bible features in real services, safely, and learn from them. For the first services **nothing goes on screen by itself**. The engine offers verses in the operator's queue, and the operator decides. After a few services, the after-service report shows whether it's safe to let confident picks go up automatically.

The printable one-page checklist is in [sunday-checklist.md](sunday-checklist.md).

> The Windows scripts and live sound-card input haven't been run on a Windows PC yet (development happens in a Linux cloud container). Treat the first install as part of the trial: note any error messages exactly, and bring them back.

## 1. What you need

| | Minimum | Better |
|---|---|---|
| PC | Windows 10/11, 4-core CPU (Intel i5 / Ryzen 5, 2018 or newer), 8 GB RAM, 3 GB free disk | NVIDIA GPU: larger, more accurate models in real time |
| Audio in | a USB audio interface with a line input (any 2-channel interface), **or** a digital mixer with USB audio (X32/M32, Allen & Heath, Yamaha TF…) | |
| Cable | mixer aux send or direct out → interface line input (usually 6.35 mm jack or XLR) | |
| Screens | the projector / LED processor on a second output (HDMI), **or** OBS on the same PC | a separate monitor for the operator |
| Internet | once, for installation | not needed during the service |

## 2. Install (once, ~20 minutes)

1. **Python:** install Python 3.12 from <https://www.python.org/downloads/>. On the first installer screen, tick **"Add python.exe to PATH"**. (Or in a terminal: `winget install Python.Python.3.12`.)
2. **The engine:** on GitHub, open the repository, choose the branch with the latest work, then **Code → Download ZIP**. Unzip it to a simple folder, e.g. `C:\Projection`. (With git: `git clone` it there.)
3. Open `C:\Projection\scripts\windows` and double-click **`1 - setup (once).bat`**. It installs everything into the project folder (nothing system-wide apart from Python) and saves the speech models (~700 MB) so services don't need internet. It ends with a health check.
4. Optional: `winget install Gyan.FFmpeg`, only needed to replay recordings.

## 3. Connect the sound

The engine needs a clean feed of the **pastor's microphone**, not the room and not the band.

* **Analogue or digital desk + USB interface:** use a free aux send. Turn up the send only on the pulpit mic(s) and the Bible-reading mic. Set it **pre-fader**, so the level doesn't change when the sound engineer rides the main fader. Patch the aux output into the interface's line input.
* **USB mixer (X32/M32 etc.):** the pastor's channel is already on USB. Note its USB channel number. Channel 1 in the mixer is `0` here.
* Keep music out of this feed if you can. Turn detection off during worship anyway (key `D`).

Then:

1. Double-click **`2 - check before service.bat`**. It lists the audio inputs. Note the name of yours (part of it is enough, e.g. `Focusrite` or `X32`).
2. Open **`settings.bat`** in Notepad and set `DEVICE=` to that name, and `CHANNEL=` if it's a multi-channel mixer. Also set `MODEL=` to the model the check suggested. Leave `AUTO=no`.
3. Run the check again and **talk into the pulpit mic** during the 10-second test. Aim for "input level is good" (speech around −25 dBFS, peaks below −6). Too quiet: raise the aux send / interface gain. Clipping: lower it.

If the device appears several times (MME, WASAPI…), the scripts prefer WASAPI. If a multi-channel USB mixer only shows 2 channels, try `HOSTAPI=WDM-KS`, or route the pastor's channel to USB outputs 1–2 on the mixer.

## 4. Connect the screens

Start **`3 - start service.bat`** once to try it. The console opens in the browser. Then put the display on the screen:

* **Projector / LED wall on a second output:** open `http://127.0.0.1:8765/display` in Edge or Chrome on that screen and press `F11`, or use the kiosk line in `3 - start service.bat`.
* **OBS:** add a **Browser** source with the URL `http://127.0.0.1:8765/display?layout=lower-third` (stream overlay) or `/display` (full screen), 1920×1080. Untick "Shutdown source when not visible". See [display.md](display.md) for scene switching.

Choose a theme in the console (top bar). `high-contrast` reads best on LED walls.

## 5. Rehearsal (midweek, 20 minutes)

1. Start `3 - start service.bat`. Someone stands at the pulpit and reads, naturally:
   * "Turn with me to John 3:16" · "Romans chapter 8 verse 28" · "verse 31" · "Psalm 23" · "First Corinthians 13 verses 4 to 7" · "read it in the King James".
2. The operator watches the transcript (left) and the queue (middle). Each reference should appear in the queue within 1–3 seconds. Press `1` (preview), then `Enter` (live). Check it on the real screen.
3. Try the safety keys: `Esc` (clear), `B` (blackout), `U` (undo), `/` (search by hand).
4. Run `4 - after service report.bat` to see the report.

## 6. On Sunday

See the [checklist](sunday-checklist.md). The operator's loop:

* **Worship:** press `D` so "verse 2" in a song isn't read as scripture. Press `D` again when the sermon starts. With **Follow songs** on (`S`), a recognised song appears in the queue as ♪: press `1`, then `Enter`, and the slides follow the singing. Correct it any time with the section buttons. This works best if the engine gets the vocal feed during worship.
* **A verse is called:** it appears in the queue with the words it came from. Press `1` to preview it. If it's right, press `Enter`. If not, press `X` to dismiss it, or `/` and type the right one.
* **Long passages:** `→` and `←` (or a presentation clicker) move through the pages.
* **Something wrong on screen:** `Esc` clears, `U` goes back.
* **The pastor names a translation** we don't have (NIV, NLT…): the console shows "NIV is not installed - showing KJV". That's expected until licences are in place.

## 7. After the service

1. Run **`4 - after service report.bat`**. It shows:
   * how many picks waited in the queue, and how many were taken, dismissed or ignored;
   * of the picks the engine was **sure** about, how many the operator took as they were. This is the number that decides when to switch auto-projection on;
   * verses the operator had to find by hand (the engine missed them).
2. Keep the log: `data\logs\service-YYYY-MM-DD.jsonl` (or "export CSV" in the console).

## 8. When to turn auto-projection on

When the report says so: after **10 or more** sure picks across services, with **at least 95%** taken as they were. Set `AUTO=yes` in `settings.bat`. The operator still watches, and `U` or `Esc` fixes a wrong pick. The report then counts auto picks the operator corrected within 15 seconds. If that goes above a few percent, turn it off again.

## 9. Recording services to improve the engine (with consent)

Real recordings of your preachers are the most valuable thing for improving recognition. Nigerian-accented speech especially hasn't been tested yet.

1. **Ask first.** Suggested wording: *"We're testing software that puts Bible verses on the screen when they're read. May we record the sermon audio to test and improve it? The recording stays on the church computer, is used only for this, and you can ask for it to be deleted at any time."*
2. Use **`3b - start service and record (with consent).bat`**. It asks who agreed and refuses to record without an answer. Audio, the transcript and what was detected go to `data\recordings\<date_time>\`.
3. Afterwards, turn a recording into a test item:
   `engine\.venv\Scripts\python -m projector.bench draft data\recordings\<date_time>`
   This writes `corpus\real\real-<date_time>.item.json`. Open it, listen to the audio, and correct the transcript where needed. Then make sure **every** verse call is in `events`: the engine's guesses are there already, so add the ones it missed and fix wrong ones. Finally, delete the line `"draft": true`. The format is in [corpus.md](corpus.md).
4. Recordings never go into git (`corpus/audio` and `data/recordings` are excluded). Share the corrected `.item.json` files, plus the audio through private storage if the speaker agreed. With them, the next development round can measure accuracy on your preachers and tune the thresholds.

## 10. Troubleshooting

| Problem | Try |
|---|---|
| "Python was not found" | reinstall Python with "Add python.exe to PATH" ticked, then close and reopen the window |
| check says "no speech heard on this input" | wrong `DEVICE`/`CHANNEL`; aux send turned down; mic muted at the desk; Windows Settings → Privacy → Microphone → allow desktop apps |
| text appears 3+ seconds late | use the smaller model the check suggests (`MODEL=tiny.en`); close other programs; a PC with an NVIDIA GPU helps most |
| many wrong words | check the level (too quiet or clipping); feed only the pulpit mic; try `MODEL=small.en` if the PC is fast enough |
| a book is always misheard (e.g. "Isaiah" as "my life") | note it in the log. It can be added to the spoken-name list (`engine/projector/bible/aliases.py`) |
| screen shows nothing | is the engine window still open? reload the display page (F5): it reconnects and shows what's live |
| "port 8765 is in use" | the engine is already running in another window; close it, or set `PORT=8766` |
| console says "reconnecting…" | the engine restarts by itself after a crash (a few seconds) and the screen comes back as it was. If the window was closed: start `3 - start service.bat` again |
| console says "input lost … retrying" | the audio interface or mixer feed dropped: check the USB cable; listening carries on by itself once it is back |

When something fails, copy the exact text from the black window. It says what went wrong.
