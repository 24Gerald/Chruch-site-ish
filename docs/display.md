# Display and OBS

The screen is a web page served by the engine. Anything that can show a web page can show it: OBS (Browser Source), vMix (Web Browser input), other presentation software with a web/browser element, or a browser fullscreen on the projector or LED-wall output.

Content is pushed over a WebSocket. In testing, the page confirmed it had drawn a new slide 12–30 ms after the push.

![John 3:16, classic theme](images/display-1-fullscreen-classic-john-3-16.jpg)

## Start it

```bash
cd engine
pip install -e ".[server]"                       # (plus ".[asr,audio]" for live listening)
python -m projector.display serve                # display + control API only
python -m projector live --device "X32" --channel 0    # listen, detect and project
```

| URL | Use |
|---|---|
| `http://127.0.0.1:8765/display` | full screen (projector, LED wall, TV) |
| `http://127.0.0.1:8765/display?layout=lower-third` | lower third over the camera, for the livestream (transparent) |
| `…/display?theme=high-contrast` | force a theme on this screen only |
| `…/display?name=stage&debug=1` | name a screen (shown in /api/state); `debug` shows a connection dot |

Control from the command line (the operator console comes in Phase 5):

```bash
python -m projector.display show JHN.3.16-18 -t KJV
python -m projector.display next | prev | clear | undo | blackout on | theme modern
```

## OBS Studio

1. **Sources → + → Browser.** URL `http://127.0.0.1:8765/display?layout=lower-third` (stream overlay) or `/display` (full screen). Width 1920, height 1080. Leave *Custom CSS* empty.
2. Untick **Shutdown source when not visible**, so the page stays connected and is instantly up to date when the scene comes back.
3. Optional scene control: **Tools → WebSocket Server Settings →** tick *Enable*, note the port (4455) and set a password. Then start the engine with one of:

```bash
# switch to the "Scripture" scene when a verse goes up, back to the previous scene on clear
python -m projector.display serve --obs ws://127.0.0.1:4455 --obs-password PW --obs-scene Scripture
# or keep the camera scene and just show / hide the overlay source
python -m projector.display serve --obs ws://127.0.0.1:4455 --obs-password PW --obs-overlay-scene Main --obs-overlay-source "Scripture overlay"
```

If OBS isn't running or the password is wrong, the screens still work. The problem shows at `GET /api/obs`, and the engine keeps trying to reconnect.

![Lower third over a camera shot](images/display-3-lower-third-psalm-23.jpg)

## Projector / second monitor without OBS

Open the page fullscreen in kiosk mode on the second display:

```
chrome --kiosk http://127.0.0.1:8765/display
msedge --kiosk http://127.0.0.1:8765/display --edge-kiosk-type=fullscreen
```

To drive a screen connected to **another PC** on the church network, start the engine with `--host 0.0.0.0 --token SOMESECRET` and open `http://ENGINE-PC-IP:8765/display` there. Display pages only receive. Control calls must send the token.

## Fitting text

The page does the fitting, because only it knows the real screen size and fonts:

1. Verses are packed onto pages at the theme's preferred size (`font_size_vh`).
2. A verse that is too long for a page is shrunk towards `min_font_vh`, and split at words if it still doesn't fit (with "…").
3. The whole slide then uses the biggest size, up to `max_font_vh`, that fits every page, so a short verse is big and a long passage stays readable.
4. Pages are numbered on the reference line ("1/4"). `next` / `prev` move through them.

Sizes are in `vh` (percent of screen height), so a theme looks the same on a 720p projector and a 4K wall.

![Romans 8:28-39 page 1 of 4](images/display-2-fullscreen-classic-romans-8-page-1.jpg)

## Themes

JSON files in `data/themes/` (see `engine/projector/display/themes.py` for every option): `classic`, `modern`, `high-contrast` (LED walls, bright rooms), `lower-third`. Copy one to make your own. Choose per layout with `theme NAME --layout fullscreen`, or per screen with `?theme=`. Fonts are system fonts, so nothing is downloaded and it works offline.

![Modern theme](images/display-4-fullscreen-modern-philippians-4-13.jpg)

## Reliability

* A page that reloads or reconnects (OBS restarted, network blip) gets the current slide immediately. While disconnected it keeps showing what it had, instead of going blank.
* Blackout covers full screens in black and hides the lower third.
* `undo` goes back to the previous slide; the last 50 are kept.
* A translation that isn't installed falls back to the default, with a note for the operator (never on screen).

## Checking it

```bash
python -m projector.display serve &
node display/tests/smoke.mjs http://127.0.0.1:8765 [screenshot-folder]
```

The browser check covers: a single verse grows to fill the screen; long passages split and every page fits; the longest verse in the Bible (Esther 8:9) on a portrait screen; the lower third; all themes; reload; blackout; clear; push-to-paint time.
