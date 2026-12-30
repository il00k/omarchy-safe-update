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


def on_battery(sys_root: Path | None = None) -> bool:
    root = sys_root or Path("/sys/class/power_supply")
    if not root.is_dir():
        return False
    batteries = []
    mains_online = False
    for entry in root.iterdir():
        kind = _read_text(entry / "type").lower()
        if kind == "mains":
            online = _read_text(entry / "online")
            if online == "1":
                mains_online = True
        elif kind == "battery":
            batteries.append(entry)
    if not batteries:
        return False
    if mains_online:
        return False
    for battery in batteries:
        status = _read_text(battery / "status").lower()
        if status in {"charging", "full", "not charging"}:
            return False
    return True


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


def metered_network(runner: Runner = run) -> bool:
    if which("nmcli"):
        result = runner(["nmcli", "-t", "-f", "GENERAL.METERED", "device", "show"], timeout=8)
        if result.ok:
            for line in result.stdout.splitlines():
                value = line.split(":", 1)[-1].strip().lower()
                if value in {"yes", "guess-yes"}:
                    return True
            return False
    env_flag = os.environ.get("OSU_METERED")
    if env_flag is not None:
        return env_flag.strip() in {"1", "true", "yes"}
    return False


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

    if wait.get("on_battery") and on_battery(sys_root):
        minimum = int(wait.get("min_battery_percent") or 0)
        percent = battery_percent(sys_root)
        if minimum <= 0 or percent is None or percent < minimum:
            reasons.append("the computer is on battery")

    if wait.get("metered") and metered_network(runner):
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
