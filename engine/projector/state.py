"""Crash recovery: what's on screen and the operator's settings survive a restart.

The console hub writes ``data/state.json`` on every change (atomically: write a temp
file, then rename, so a crash mid-write never leaves a broken file). On start the
engine reads it back:

* settings (translation, theme, CCLI number, auto / listen / follow / suggest switches)
  are always restored;
* the live slide, page, blackout and preview are restored if the state is recent
  (default 4 hours: the same service), so a crash or an accidental close puts the same
  thing straight back on the screens, which reconnect by themselves.
"""

from __future__ import annotations

import json
import os
import time
from pathlib import Path

STATE_PATH = Path(__file__).resolve().parents[2] / "data" / "state.json"
MAX_AGE_S = 4 * 3600


def save(path: Path, data: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps({**data, "saved_at": time.time()}, ensure_ascii=False), encoding="utf-8")
    os.replace(tmp, path)


def load(path: Path) -> dict | None:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def restore(console, path: Path = STATE_PATH, max_age_s: float = MAX_AGE_S) -> str:
    """Put saved settings (always) and screen state (if recent) back. Returns what was restored."""
    from dataclasses import fields

    from projector.display.slides import Slide

    st = load(path)
    if not st:
        return "nothing to restore"
    names = {f.name for f in fields(console.settings)}
    for k, v in (st.get("settings") or {}).items():
        if k in names:
            setattr(console.settings, k, v)
    hub = console.display
    for layout, theme in (st.get("layout_themes") or {}).items():
        if theme in hub.themes:
            hub.layout_themes[layout] = theme
    age = time.time() - float(st.get("saved_at", 0))
    if age > max_age_s:
        return f"settings restored (screen state from {age / 3600:.0f} h ago not restored)"
    slide_fields = {f.name for f in fields(Slide)}

    def slide(d):
        return Slide(**{k: v for k, v in d.items() if k in slide_fields}) if d else None

    hub.live = slide(st.get("live"))
    hub.preview = slide(st.get("preview"))
    hub.page = int(st.get("page") or 0)
    hub.blackout = bool(st.get("blackout"))
    what = hub.live.title if hub.live else "nothing"
    return f"settings and screen restored (live: {what}{', blackout' if hub.blackout else ''})"
