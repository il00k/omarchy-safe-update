"""Persistent updater state, status for the bar, and a short history log."""

from __future__ import annotations

import fcntl
import json
import os
import time
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Iterator

from osu.atomic import read_json, write_json, write_text
from osu.paths import ensure_private_dir, history_file, lock_file, state_dir, status_file

PHASES = (
    "idle",
    "checking",
    "ready",
    "waiting",
    "installing",
    "health",
    "failed",
    "paused",
    "cancelled",
)


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


def iso(dt: datetime | None = None) -> str:
    return (dt or utcnow()).replace(microsecond=0).isoformat()


def parse_iso(value: str | None) -> datetime | None:
    if not value:
        return None
    try:
        parsed = datetime.fromisoformat(value)
    except ValueError:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed


def pause_is_active(state: dict[str, Any]) -> bool:
    until = parse_iso(state.get("paused_until") or "")
    if until and until > utcnow():
        return True
    if state.get("phase") == "paused" and not state.get("paused_until"):
        return True
    return False


def default_state() -> dict[str, Any]:
    return {
        "schema": 1,
        "phase": "idle",
        "color": "gray",
        "label": "Not checked yet",
        "detail": "No check has run yet.",
        "checked": False,
        "retry_needed": False,
        "pending_count": 0,
        "risk": "none",
        "packages": [],
        "categories": {},
        "waiting_for": [],
        "approved_at": "",
        "paused_until": "",
        "timers_enabled": True,
        "last_check": "",
        "last_download": "",
        "last_result": "",
        "backup_id": "",
        "health": [],
        "news": [],
        "seen_news": [],
        "cancel_requested": False,
        "pending_items": [],
        "reboot_needed": False,
        "recovery": {"detected": False},
        "snapshot_strategy": "",
        "snapshot_detail": "",
        "arch_news_items": [],
        "arch_news_blocking": False,
        "arch_news_acknowledged_ids": [],
        "arch_news_offline": False,
        "arch_news_warning": "",
        "preflight": [],
        "preflight_ok": True,
        "health_results": [],
        "failed_units": [],
        "pacnew_files": [],
        "last_update_at": "",
        "arch_news_checked_at": "",
        "snapshot_taken": False,
        "snapshot_configured": False,
        "snapshot_number": None,
        "snapshot_status": "",
        "snapshot_source": "",
        "snapshot_boot_entry_missing": False,
        "update_exit_code": None,
        "packages_changed": None,
        "failure_reason": "",
        "update_warnings": [],
        "updated_at": iso(),
    }


# Fields copied as-is from state into status.json for the bar and the window.
PUBLIC_EXTRAS = (
    "pending_items",
    "reboot_needed",
    "recovery",
    "snapshot_strategy",
    "snapshot_detail",
    "snapshot_configured",
    "snapshot_taken",
    "snapshot_number",
    "snapshot_status",
    "snapshot_boot_entry_missing",
    "update_exit_code",
    "packages_changed",
    "failure_reason",
    "update_warnings",
    "arch_news_items",
    "arch_news_blocking",
    "arch_news_acknowledged_ids",
    "arch_news_offline",
    "arch_news_warning",
    "preflight",
    "preflight_ok",
    "health_results",
    "failed_units",
    "pacnew_files",
    "last_update_at",
)


def state_path() -> Path:
    return state_dir() / "state.json"


def load_state() -> dict[str, Any]:
    ensure_private_dir(state_dir())
    data = read_json(state_path(), default=None)
    if not isinstance(data, dict):
        return default_state()
    merged = default_state()
    merged.update(data)
    return merged


def save_state(state: dict[str, Any]) -> None:
    ensure_private_dir(state_dir())
    state["updated_at"] = iso()
    write_json(state_path(), state)
    write_json(status_file(), public_status(state))


def public_status(state: dict[str, Any]) -> dict[str, Any]:
    defaults = default_state()
    extras = {key: state.get(key, defaults[key]) for key in PUBLIC_EXTRAS}
    return extras | {
        "schema": 1,
        "phase": state.get("phase", "idle"),
        "color": state.get("color", "gray"),
        "label": state.get("label", "No updates"),
        "detail": state.get("detail", ""),
        "risk": state.get("risk", "none"),
        "waiting_for": list(state.get("waiting_for") or []),
        "package_count": int(state.get("pending_count") or len(state.get("packages") or [])),
        "packages": list(state.get("packages") or []),
        "categories": dict(state.get("categories") or {}),
        "retry_needed": bool(state.get("retry_needed")),
        "checked": bool(state.get("checked")),
        "last_check": state.get("last_check", ""),
        "updated_at": state.get("updated_at", ""),
    }


def append_history(event: dict[str, Any], keep_days: int = 90) -> None:
    ensure_private_dir(state_dir())
    path = history_file()
    event = dict(event)
    event.setdefault("at", iso())
    line = json.dumps(event, sort_keys=True)
    cutoff = utcnow() - timedelta(days=keep_days)
    kept: list[str] = []
    existing: list[str] = []
    if path.is_file() and not path.is_symlink():
        try:
            existing = path.read_text(encoding="utf-8").splitlines()
        except OSError:
            existing = []
    for raw in [*existing, line]:
        try:
            item = json.loads(raw)
        except ValueError:
            continue
        stamp = parse_iso(item.get("at")) if isinstance(item, dict) else None
        if stamp is None or stamp >= cutoff:
            kept.append(raw)
    # Rewritten atomically, so a symlink planted at the history path is
    # refused instead of followed.
    write_text(path, "\n".join(kept) + ("\n" if kept else ""))


# A lock file planted as a symlink must never make this app create or open
# a file somewhere else. O_NOFOLLOW is on every supported platform; without
# it the open still works, it just loses that extra guard.
_LOCK_FLAGS = os.O_CREAT | os.O_RDWR | getattr(os, "O_NOFOLLOW", 0)


def _open_lock() -> int:
    return os.open(lock_file(), _LOCK_FLAGS, 0o600)


def lock_held() -> bool:
    """True when another process holds this app's lock, e.g. an update in progress."""
    ensure_private_dir(state_dir())
    fd = _open_lock()
    try:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        return True
    else:
        fcntl.flock(fd, fcntl.LOCK_UN)
        return False
    finally:
        os.close(fd)


@contextmanager
def exclusive_lock(timeout: float = 30) -> Iterator[None]:
    ensure_private_dir(state_dir())
    fd = _open_lock()
    start = time.time()
    try:
        while True:
            try:
                fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
                break
            except BlockingIOError:
                if time.time() - start >= timeout:
                    raise TimeoutError("another omarchy-safe-update run is in progress")
                time.sleep(0.2)
        yield
    finally:
        try:
            fcntl.flock(fd, fcntl.LOCK_UN)
        finally:
            os.close(fd)
