"""Display and notification options.

Every option is off on a fresh install, so the default look follows the
Omarchy theme. Status never relies on color alone: a shape and a text label
are always shown, and the options only add emphasis on top of that floor.
"""

from __future__ import annotations

from typing import Any

PALETTES = {"theme", "colorblind-safe"}

# Always shown, so color is never the only signal.
SHAPES = {
    "blue": "▴",
    "orange": "▪",
    "gray": "•",
}

# distinct_shapes: larger, bolder versions of the same shapes.
BOLD_SHAPES = {
    "blue": "▲",
    "orange": "■",
    "gray": "●",
}

TONES = {
    "blue": "ready",
    "orange": "attention",
    "gray": "idle",
}


def settings(cfg: dict[str, Any] | None) -> dict[str, Any]:
    raw = (cfg or {}).get("accessibility") or {}
    palette = str(raw.get("color_palette") or "theme")
    if palette not in PALETTES:
        palette = "theme"
    return {
        "color_palette": palette,
        "status_text_labels": bool(raw.get("status_text_labels", False)),
        "high_contrast": bool(raw.get("high_contrast", False)),
        "distinct_shapes": bool(raw.get("distinct_shapes", False)),
        "large_text": bool(raw.get("large_text", False)),
        "plain_notifications": bool(raw.get("plain_notifications", False)),
        "reduced_motion": bool(raw.get("reduced_motion", False)),
    }


def shape_for(color: str, *, bold: bool = False) -> str:
    table = BOLD_SHAPES if bold else SHAPES
    return table.get(color, table["gray"])


def tone_for(color: str) -> str:
    return TONES.get(color, "idle")


ICON_GLYPHS = {
    "current": "●",
    "updates": "▲",
    "retry": "◆",
    "error": "■",
}

ERROR_LABELS = {
    "Check failed",
    "Failed",
    "Stopped",
    "Needs attention",
    "Status unavailable",
    "Package conflict",
    "Interrupted",
}
# Finished, but something needs a look: never the "up to date" shape.
WARNING_LABELS = {"Finished with warnings"}


def icon_state(status: dict[str, Any]) -> str:
    """Bar icon state. Shape carries the meaning when color is not enough."""
    phase = str(status.get("phase") or "idle")
    label = str(status.get("label") or "")
    if phase == "failed" or label in ERROR_LABELS:
        return "error"
    if phase in {"paused", "checking", "cancelled"}:
        return "current"
    if status.get("retry_needed") or phase == "waiting" or label in WARNING_LABELS:
        return "retry"
    categories = status.get("categories") or {}
    notices = list(categories.get("plugins") or []) + list(categories.get("themes") or [])
    if phase in {"ready", "installing", "health"} or int(status.get("package_count") or 0) > 0 or notices:
        return "updates"
    return "current"


def icon_glyph(status: dict[str, Any]) -> str:
    return ICON_GLYPHS[icon_state(status)]


def bar_text(label: str, color: str, look: dict[str, Any]) -> str:
    """Shape and words are always present; options only add emphasis."""
    parts = [shape_for(color, bold=bool(look.get("distinct_shapes"))), label or "Safe Update"]
    if look.get("status_text_labels"):
        parts.append(f"({tone_for(color)})")
    return " ".join(parts)


def notification_text(headline: str, body: str, look: dict[str, Any]) -> tuple[str, str]:
    headline = headline.replace("\n", " ").strip()
    body = body.replace("\n", " ").strip()
    if look.get("plain_notifications"):
        headline = f"Safe Update: {headline}" if headline else "Safe Update"
        if body and not body.endswith("."):
            body = body + "."
    return headline[:120], body[:400]
