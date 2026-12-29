"""Display themes: JSON files in data/themes/. Sizes are in vh (percent of screen height),
so a theme looks the same on a 720p projector, a 1080p TV and a 4K LED wall."""

from __future__ import annotations

import json
from pathlib import Path

THEMES_DIR = Path(__file__).resolve().parents[3] / "data" / "themes"

DEFAULT_THEME: dict = {
    "name": "classic",
    "label": "Classic (white on black)",
    "background": "#000000",
    "color": "#ffffff",
    "font_family": "Georgia, 'Times New Roman', serif",
    "font_size_vh": 7.0,  # preferred size; pages are split so text fits at this size
    "min_font_vh": 4.0,  # shrink down to this before splitting a verse
    "max_font_vh": 10.0,  # short verses grow up to this
    "line_height": 1.3,
    "text_align": "center",
    "text_shadow": "0 0.3vh 1vh rgba(0,0,0,0.8)",
    "padding_vh": 6.0,
    "verse_numbers": True,
    "reference_position": "bottom",  # top | bottom
    "reference_size_vh": 4.0,
    "reference_color": "#d9c27a",
    "band": None,  # lower-third: background of the text band, e.g. "rgba(0,0,0,0.75)"
    "band_height_vh": 30,
    "fade_ms": 250,
    "uppercase": False,
}


def load_themes(folder: Path = THEMES_DIR) -> dict[str, dict]:
    themes = {"classic": dict(DEFAULT_THEME)}
    if folder.is_dir():
        for p in sorted(folder.glob("*.json")):
            t = {**DEFAULT_THEME, **json.loads(p.read_text(encoding="utf-8"))}
            t.setdefault("name", p.stem)
            themes[t["name"]] = t
    return themes
