# Installing, updating and staying up

## Install on the church PC

**Installer (recommended).** Run `ChurchProjector-Setup-<version>.exe`. You can get it from the repository's Releases page, or from the `build-windows` workflow's artifacts in the Actions tab.

* It installs for the current Windows user. No administrator rights are needed.
* It installs to `%LOCALAPPDATA%\Programs\Church Projector`.
* That folder holds everything: its own Python, the tiny.en and base.en speech models, the five Bibles, the hymns and the suggestion index. It works offline from the first service, and nothing else on the PC is changed.
* At the end, it opens `settings.bat`. Set the audio input, the mixer channel and the CCLI number there.

The Start menu folder **Church Projector** has:

* Start service
* Start service and record (with consent)
* Check before service
* After-service report
* Manual slides only
* Update
* Settings

If you want small.en as well, run `1 - setup (once).bat`. It still works in an installed copy and only checks the PC.

**From a git checkout (developers).** Run `scripts/windows/1 - setup (once).bat`. It needs Python 3.11 or newer, and it makes `engine\.venv`. All the other scripts work the same way in both kinds of install. `settings.bat` uses the installer's Python if there is one.

Uninstalling removes the program. It keeps `data\` (songs you imported, logs, recordings, the saved screen state) and your `settings.bat`.

## Update (between services)

Run **Update (between services)**, which is `5 - update (between services).bat`. You can also type:

```
python -m projector update --check     # is there a newer version? changes nothing
python -m projector update             # install it
python -m projector update --rollback  # back to the version before the last update
```

* **It refuses while the console is running.** It can never change anything during a service.
* **In an installed copy:**
  1. It downloads the newest GitHub release zip.
  2. It checks the zip against the published sha256. If the zip is damaged or tampered with, nothing is changed.
  3. It backs up the current program files to `data\updates\backup-<version>.zip`.
  4. It replaces the program files: the engine, the display and console pages, the scripts and the docs.
* **In a git checkout:** it runs `git pull --ff-only`. If program files were edited on this PC, it stops and says so.
* **Never touched:** `data\` (Bibles, songs, licences, logs, recordings, models) and `settings.bat`.
* **Dependencies:** if the new version needs different Python packages, it installs them. This needs internet.

**Publishing a release.**

1. Set the version in `engine/projector/__init__.py` and `engine/pyproject.toml`.
2. Push a tag `v<version>`.

The `build-windows` workflow then does all of this on a real Windows machine:

1. Builds the zip and the installer.
2. Installs the installer silently.
3. Runs the speech sample through the installed copy.
4. Uninstalls it.
5. Publishes the release.

## Staying up for a whole service

| What goes wrong | What happens |
|---|---|
| the engine crashes | **Start service** runs it under the supervisor (`python -m projector supervise live ...`). The engine is started again after 1, 2, 5, 10, then 30 s. Closing the window or pressing Ctrl+C stops both. |
| the engine restarts or the PC reboots | The screen comes back as it was. The live slide, the preview, the page, blackout and the theme are saved in `data\state.json` at every change. They are restored if they are less than 4 hours old. Settings (auto on/off, translation, CCLI) are always restored. The display pages reconnect by themselves. |
| the USB interface or mixer feed is unplugged | The console shows "input lost ... retrying". The input is reopened every few seconds, and listening carries on when it is back. The screens keep what they show. |
| the PC wants to sleep or blank the screen | While a service runs, Windows is asked to stay awake and keep the display on. |
| something odd happened | Look in `data\logs\engine.log` and `supervisor.log` (rotating, 5 x 1 MB). There is also the service log for the after-service report. |
| is it all right? | `http://127.0.0.1:8765/api/health` shows the version, uptime, engine status, connected screens and consoles, and what is live. |

## What has and has not been tested

* **Tested here (Linux), and in CI on Linux and Windows:**
  * state save and restore;
  * supervisor restarts;
  * input reopening;
  * the update code (release zip with good and bad sha256, path-escape zips, backup and rollback, git mode, refusal during a service);
  * the health endpoint.
* **Tested only by the build-windows workflow:**
  * the installer itself;
  * the bundled Python;
  * the silent install, run and uninstall.

  Check that run's result before giving the installer to a church.
* **Not tested anywhere yet:**
  * a real unplug and replug of a USB audio interface;
  * sleep prevention on a real PC;
  * an update over a real church internet connection.
