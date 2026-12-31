"""Wait-while conditions: battery, metered network, fullscreen, processes, idle."""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any, Callable

from osu.runner import Result, run, which
from osu.validate import valid_process

Runner = Callable[..., Result]


def _read_text(path: Path) -> str:
    try:
        return path.read_text(encoding="utf-8").strip()
    except OSError:
        return ""


def battery_state(sys_root: Path | None = None) -> str:
    """Return ac, battery, none (desktop), or unknown."""
    root = sys_root or Path(os.environ.get("OSU_POWER_SUPPLY_DIR", "/sys/class/power_supply"))
    if not root.is_dir():
        return "unknown"
    batteries = []
    mains_online = False
    saw_mains = False
    try:
        entries = list(root.iterdir())
    except OSError:
        return "unknown"
    for entry in entries:
        kind = _read_text(entry / "type").lower()
        if kind in {"mains", "usb", "usb_pd", "usb_c"}:
            saw_mains = True
            online = _read_text(entry / "online")
            if online == "1":
                mains_online = True
            elif online not in {"0", "1"}:
                return "unknown"
        elif kind == "battery":
            batteries.append(entry)
    if mains_online:
        return "ac"
    if not batteries:
        return "none" if saw_mains or not entries else "unknown"
    statuses = [_read_text(battery / "status").lower() for battery in batteries]
    if any(status == "" for status in statuses):
        return "unknown"
    if any(status == "discharging" for status in statuses):
        return "battery"
    if all(status in {"charging", "full", "not charging"} for status in statuses):
        return "ac"
    return "unknown"


def on_battery(sys_root: Path | None = None) -> bool:
    return battery_state(sys_root) == "battery"


def battery_percent(sys_root: Path | None = None) -> int | None:
    root = sys_root or Path("/sys/class/power_supply")
    if not root.is_dir():
        return None
    values = []
    for entry in root.iterdir():
        if _read_text(entry / "type").lower() != "battery":
            continue
        raw = _read_text(entry / "capacity")
        if raw.isdigit():
            values.append(int(raw))
    if not values:
        return None
    return min(values)


def metered_state(runner: Runner = run) -> str:
    """Return yes, no, or unknown. Unknown must block a scheduled download or install."""
    env_flag = os.environ.get("OSU_METERED")
    if env_flag is not None:
        value = env_flag.strip().lower()
        if value in {"1", "true", "yes"}:
            return "yes"
        if value in {"0", "false", "no"}:
            return "no"
        return "unknown"
    override = os.environ.get("OSU_NMCLI")
    argv = [override] if override else (["nmcli", "-t", "-f", "GENERAL.METERED", "device", "show"] if which("nmcli") else None)
    if argv is None:
        return "unknown"
    result = runner(argv, timeout=8)
    if not result.ok:
        return "unknown"
    saw_no = False
    saw_unknown = False
    for line in result.stdout.splitlines():
        value = line.split(":", 1)[-1].strip().lower()
        if not value:
            continue
        # nmcli prints values such as "no (guessed)" and "yes (guessed)".
        # Loopback and unused devices often report "unknown"; those must not
        # hide a real yes/no from the active connection.
        if value.startswith("yes") or value in {"guess-yes"}:
            return "yes"
        if value.startswith("no") or value in {"guess-no"}:
            saw_no = True
        else:
            saw_unknown = True
    if saw_no:
        return "no"
    return "unknown" if saw_unknown else "unknown"


def metered_network(runner: Runner = run) -> bool:
    return metered_state(runner) == "yes"


def fullscreen_app(runner: Runner = run) -> bool:
    if not which("hyprctl"):
        return False
    result = runner(["hyprctl", "clients", "-j"], timeout=5)
    if not result.ok or not result.stdout.strip():
        return False
    try:
        clients = json.loads(result.stdout)
    except json.JSONDecodeError:
        return False
    if not isinstance(clients, list):
        return False
    for client in clients:
        if not isinstance(client, dict):
            continue
        fullscreen = client.get("fullscreen")
        if fullscreen in {1, 2, True, "1", "2"}:
            return True
    return False


def process_running(name: str, runner: Runner = run) -> bool:
    if not valid_process(name):
        return False
    result = runner(["pgrep", "-x", name], timeout=5)
    if result.returncode == 0 and result.stdout.strip():
        return True
    result = runner(["pgrep", "-f", name], timeout=5)
    return result.returncode == 0 and bool(result.stdout.strip())


def idle_seconds(runner: Runner = run) -> int | None:
    if which("hyprctl"):
        result = runner(["hyprctl", "idle"], timeout=5)
        if result.ok:
            text = result.stdout.strip()
            if text.isdigit():
                value = int(text)
                return value // 1000 if value > 10000 else value
    return None


def disk_free_gb(path: str = "/") -> float:
    stats = os.statvfs(path)
    return (stats.f_bavail * stats.f_frsize) / (1024 ** 3)


def evaluate_wait(
    cfg: dict[str, Any],
    *,
    runner: Runner = run,
    sys_root: Path | None = None,
    disk_path: str = "/",
) -> list[str]:
    """Return human-readable reasons the install must wait. Empty means go."""
    reasons: list[str] = []
    min_free = float(cfg["disk"]["min_free_gb"])
    if disk_free_gb(disk_path) < min_free:
        reasons.append(f"disk space is under {int(min_free)} GB")

    wait = cfg["wait"]
    if not wait.get("enabled", True):
        return reasons

    if wait.get("on_battery"):
        power = battery_state(sys_root)
        if power == "unknown":
            reasons.append("battery status could not be determined")
        elif power == "battery":
            minimum = int(wait.get("min_battery_percent") or 0)
            percent = battery_percent(sys_root)
            if minimum <= 0 or percent is None or percent < minimum:
                reasons.append("the computer is on battery")

    if wait.get("metered"):
        metered = metered_state(runner)
        if metered == "unknown":
            reasons.append("metered-network status could not be determined")
        elif metered == "yes":
            reasons.append("the network is metered")

    if wait.get("fullscreen") and fullscreen_app(runner):
        reasons.append("an app is fullscreen")

    idle_needed = int(wait.get("idle_minutes") or 0)
    if idle_needed > 0:
        idle = idle_seconds(runner)
        if idle is not None and idle < idle_needed * 60:
            reasons.append(f"the computer has not been idle for {idle_needed} minutes")

    for name in wait.get("processes") or []:
        if process_running(name, runner):
            reasons.append(f"{name} is running")
    return reasons
