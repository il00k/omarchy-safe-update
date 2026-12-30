"""Read the active Omarchy theme colors. Text uses foreground, never muted."""

from __future__ import annotations

import tomllib
from pathlib import Path
from typing import Any

from osu.paths import home, xdg_state_home

# Fallbacks match a readable dark theme. They are used only when no theme file exists.
FALLBACK = {
    "background": "#1a1b26",
    "foreground": "#a9b1d6",
    "accent": "#7aa2f7",
    "warning": "#e0af68",
}


def theme_files() -> list[Path]:
    return [
        xdg_state_home() / "omarchy" / "current" / "theme" / "colors.toml",
        home() / ".config" / "omarchy" / "current" / "theme" / "colors.toml",
    ]


def load_theme() -> dict[str, str]:
    colors = dict(FALLBACK)
    for path in theme_files():
        if not path.is_file() or path.is_symlink():
            continue
        try:
            with path.open("rb") as handle:
                data: dict[str, Any] = tomllib.load(handle)
        except (OSError, tomllib.TOMLDecodeError):
            continue
        for key in ("background", "foreground", "accent"):
            value = data.get(key)
            if isinstance(value, str) and value.startswith("#") and len(value) in {4, 7}:
                colors[key] = value
        warning = data.get("yellow") or data.get("orange")
        if isinstance(warning, str) and warning.startswith("#"):
            colors["warning"] = warning
        break
    return colors
