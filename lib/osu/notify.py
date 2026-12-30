"""Desktop notifications through Omarchy or notify-send. Never interpolates a shell."""

from __future__ import annotations

from typing import Any, Callable

from osu.accessibility import notification_text, settings
from osu.quiet import should_notify
from osu.runner import Result, run, which

Runner = Callable[..., Result]


def send(
    cfg: dict[str, Any],
    headline: str,
    body: str,
    *,
    event: str = "ready",
    runner: Runner = run,
) -> bool:
    if not should_notify(cfg, event):
        return False
    headline, body = notification_text(headline, body, settings(cfg))
    if which("omarchy-notification-send"):
        result = runner(
            [
                "omarchy-notification-send",
                "--app-name",
                "omarchy-safe-update",
                headline,
                body,
            ],
            timeout=8,
        )
        return result.ok
    if which("notify-send"):
        result = runner(
            ["notify-send", "--app-name", "omarchy-safe-update", headline, body],
            timeout=8,
        )
        return result.ok
    return False
