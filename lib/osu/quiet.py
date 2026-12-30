"""Quiet hours: hold routine notices, still surface failed health checks."""

from __future__ import annotations

from datetime import datetime
from typing import Any


def _minutes(hhmm: str) -> int:
    hour, minute = hhmm.split(":")
    return int(hour) * 60 + int(minute)


def in_quiet_hours(cfg: dict[str, Any], now: datetime | None = None) -> bool:
    quiet = cfg.get("quiet_hours") or {}
    if not quiet.get("enabled", True):
        return False
    current = now or datetime.now().astimezone()
    minutes = current.hour * 60 + current.minute
    start = _minutes(quiet.get("start", "22:00"))
    end = _minutes(quiet.get("end", "08:00"))
    if start == end:
        return False
    if start < end:
        return start <= minutes < end
    return minutes >= start or minutes < end


def should_notify(cfg: dict[str, Any], event: str, now: datetime | None = None) -> bool:
    if not cfg.get("notifications", {}).get("desktop", True):
        return False
    urgent = event in {"health_failed", "install_failed", "snapshot_missing", "backup_failed"}
    if urgent:
        return True
    return not in_quiet_hours(cfg, now)
