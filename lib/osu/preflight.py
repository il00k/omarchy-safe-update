"""Pre-flight checks that must pass before any download or install."""

from __future__ import annotations

from pathlib import Path
from typing import Any, Callable

from osu import conditions, recovery, snapshot
from osu.runner import Result, run

Runner = Callable[..., Result]

DEFAULT_MIN_BATTERY = 30
# The filesystem the free-space check measures. Tests patch it.
DISK_PATH = "/"


def _check(name: str, ok: bool, detail: str, *, blocking: bool = True) -> dict[str, Any]:
    return {"name": name, "ok": ok, "blocking": blocking and not ok, "detail": detail}


def check_power(cfg: dict[str, Any], sys_root: Path | None = None) -> dict[str, Any]:
    power = conditions.battery_state(sys_root)
    if power in {"ac", "none"}:
        return _check("power", True, "on AC power" if power == "ac" else "no battery (desktop)")
    if power == "unknown":
        return _check("power", False, "power status could not be read", blocking=False)
    minimum = int(cfg["wait"].get("min_battery_percent") or 0) or DEFAULT_MIN_BATTERY
    percent = conditions.battery_percent(sys_root)
    if percent is not None and percent >= minimum:
        return _check("power", True, f"on battery at {percent}% (needs {minimum}%)")
    shown = "unknown" if percent is None else f"{percent}%"
    return _check("power", False, f"on battery at {shown}; plug in or charge to {minimum}%")


def check_disk(cfg: dict[str, Any], disk_path: str) -> dict[str, Any]:
    minimum = float(cfg["disk"]["min_free_gb"])
    try:
        free = conditions.disk_free_gb(disk_path)
    except OSError as exc:
        return _check("disk", False, f"free space could not be read ({exc})")
    if free >= minimum:
        return _check("disk", True, f"{free:.1f} GB free (needs {minimum:g} GB)")
    return _check("disk", False, f"only {free:.1f} GB free; free up space to {minimum:g} GB")


def check_pacman_lock(runner: Runner) -> dict[str, Any]:
    lock = recovery.lock_status(runner)
    if not lock["lock_present"]:
        return _check("pacman_lock", True, "pacman is not locked")
    if lock["pacman_running"]:
        return _check("pacman_lock", False, "pacman is running now; wait for it to finish")
    return _check(
        "pacman_lock",
        False,
        "a stale pacman lock is left over; run: omarchy-safe-update recover",
    )


def check_keyring(packages: list[str]) -> dict[str, Any]:
    """The keyring is never refreshed by a sync without upgrade. It rides the full upgrade."""
    pending = any(line.split()[0] == "archlinux-keyring" for line in packages if line.strip())
    if snapshot.omarchy_update_mentions("omarchy-update-keyring"):
        detail = "omarchy update refreshes the keyring before it upgrades packages"
    elif pending:
        detail = "archlinux-keyring is upgraded inside the same full upgrade, never in a separate sync"
    else:
        detail = "the keyring is current for this update"
    return _check("keyring", True, detail)


def run_preflight(
    cfg: dict[str, Any],
    packages: list[str],
    *,
    runner: Runner = run,
    sys_root: Path | None = None,
    disk_path: str | None = None,
) -> list[dict[str, Any]]:
    return [
        check_power(cfg, sys_root),
        check_disk(cfg, disk_path or DISK_PATH),
        check_pacman_lock(runner),
        check_keyring(packages),
    ]


def blocking_reasons(results: list[dict[str, Any]]) -> list[str]:
    return [item["detail"] for item in results if item["blocking"]]
