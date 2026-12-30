"""Display and notification options. Defaults follow the Omarchy theme."""

from __future__ import annotations

from typing import Any

PALETTES = {"theme", "colorblind-safe"}

SHAPES = {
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
        "status_text_labels": bool(raw.get("status_text_labels", True)),
        "high_contrast": bool(raw.get("high_contrast", False)),
        "distinct_shapes": bool(raw.get("distinct_shapes", True)),
        "large_text": bool(raw.get("large_text", False)),
        "plain_notifications": bool(raw.get("plain_notifications", True)),
        "reduced_motion": bool(raw.get("reduced_motion", False)),
    }


def shape_for(color: str) -> str:
    return SHAPES.get(color, SHAPES["gray"])


def tone_for(color: str) -> str:
    return TONES.get(color, "idle")


ICON_GLYPHS = {
    "current": "●",
    "updates": "▲",
    "retry": "◆",
    "error": "■",
}

ERROR_LABELS = {"Check failed", "Failed", "Stopped", "Needs attention", "Status unavailable"}


def icon_state(status: dict[str, Any]) -> str:
    """Bar icon state. Shape carries the meaning when color is not enough."""
    phase = str(status.get("phase") or "idle")
    label = str(status.get("label") or "")
    if phase == "failed" or label in ERROR_LABELS:
        return "error"
    if phase in {"paused", "checking", "cancelled"}:
        return "current"
    if status.get("retry_needed") or phase == "waiting":
        return "retry"
    categories = status.get("categories") or {}
    notices = list(categories.get("plugins") or []) + list(categories.get("themes") or [])
    if phase in {"ready", "installing", "health"} or int(status.get("package_count") or 0) > 0 or notices:
        return "updates"
    return "current"


def icon_glyph(status: dict[str, Any]) -> str:
    return ICON_GLYPHS[icon_state(status)]


def bar_text(label: str, color: str, look: dict[str, Any]) -> str:
    parts = []
    if look.get("distinct_shapes", True):
        parts.append(shape_for(color))
    if look.get("status_text_labels", True):
        parts.append(label or "Safe Update")
    if not parts:
        parts.append(shape_for(color) if look.get("distinct_shapes") else (label or "Safe Update"))
    return " ".join(parts)


def notification_text(headline: str, body: str, look: dict[str, Any]) -> tuple[str, str]:
    headline = headline.replace("\n", " ").strip()
    body = body.replace("\n", " ").strip()
    if look.get("plain_notifications", True):
        headline = f"Safe Update: {headline}" if headline else "Safe Update"
        if body and not body.endswith("."):
            body = body + "."
    return headline[:120], body[:400]
