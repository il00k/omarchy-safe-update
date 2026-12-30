"""Manage systemd user units. Never overwrite a unit file this app does not own."""

from __future__ import annotations

import os
from pathlib import Path
from typing import Any, Callable

from osu.atomic import write_text
from osu.paths import systemd_user_dir, user_bin
from osu.runner import Result, run

Runner = Callable[..., Result]

MARKER = "# Managed by omarchy-safe-update. Do not edit; change config.toml instead."
SERVICE = "omarchy-safe-update.service"
TIMER = "omarchy-safe-update.timer"
RETRY_SERVICE = "omarchy-safe-update-retry.service"
RETRY_TIMER = "omarchy-safe-update-retry.timer"
UNIT_NAMES = (SERVICE, TIMER, RETRY_SERVICE, RETRY_TIMER)


def unit_paths() -> dict[str, Path]:
    folder = systemd_user_dir()
    return {name: folder / name for name in UNIT_NAMES}


def is_managed(path: Path) -> bool:
    if not path.is_file() or path.is_symlink():
        return False
    try:
        first = path.read_text(encoding="utf-8").splitlines()[:1]
    except OSError:
        return False
    return bool(first and first[0].strip() == MARKER)


def unmanaged_units() -> list[Path]:
    found = []
    for path in unit_paths().values():
        if (path.exists() or path.is_symlink()) and not is_managed(path):
            found.append(path)
    return found


def executable() -> str:
    override = os.environ.get("OSU_EXECUTABLE")
    if override:
        return override
    candidate = user_bin() / "omarchy-safe-update"
    if candidate.exists():
        return str(candidate)
    return "omarchy-safe-update"


def render_units(cfg: dict[str, Any]) -> dict[str, str]:
    exe = executable()
    calendar = cfg["schedule"]["on_calendar"]
    delay = cfg["schedule"]["randomized_delay"]
    retry = int(cfg["schedule"]["retry_minutes"])
    service = (
        f"{MARKER}\n"
        "[Unit]\n"
        "Description=Check for Omarchy updates\n"
        "After=network-online.target\n"
        "\n"
        "[Service]\n"
        "Type=oneshot\n"
        f"ExecStart={exe} tick --scheduled\n"
        "Nice=10\n"
    )
    timer = (
        f"{MARKER}\n"
        "[Unit]\n"
        "Description=Daily Omarchy update check\n"
        "\n"
        "[Timer]\n"
        f"OnCalendar={calendar}\n"
        f"RandomizedDelaySec={delay}\n"
        "Persistent=true\n"
        "\n"
        "[Install]\n"
        "WantedBy=timers.target\n"
    )
    retry_service = (
        f"{MARKER}\n"
        "[Unit]\n"
        "Description=Retry a blocked Omarchy update check\n"
        "\n"
        "[Service]\n"
        "Type=oneshot\n"
        f"ExecStart={exe} tick --retry\n"
        "Nice=10\n"
    )
    retry_timer = (
        f"{MARKER}\n"
        "[Unit]\n"
        "Description=Retry blocked Omarchy update checks soon\n"
        "\n"
        "[Timer]\n"
        f"OnActiveSec={retry}min\n"
        f"OnUnitInactiveSec={retry}min\n"
        "Persistent=true\n"
        "\n"
        "[Install]\n"
        "WantedBy=timers.target\n"
    )
    return {
        SERVICE: service,
        TIMER: timer,
        RETRY_SERVICE: retry_service,
        RETRY_TIMER: retry_timer,
    }


def write_units(cfg: dict[str, Any]) -> list[Path]:
    blocked = unmanaged_units()
    if blocked:
        names = ", ".join(str(path) for path in blocked)
        raise FileExistsError(f"refusing to overwrite unit files this app does not own: {names}")
    folder = systemd_user_dir()
    folder.mkdir(parents=True, exist_ok=True)
    written = []
    rendered = render_units(cfg)
    for name, body in rendered.items():
        path = folder / name
        write_text(path, body, mode=0o644)
        written.append(path)
    return written


def systemctl(args: list[str], runner: Runner = run) -> Result:
    if os.environ.get("OSU_SKIP_SYSTEMCTL") == "1":
        return Result(["systemctl", "--user", *args], 0, "", "")
    return runner(["systemctl", "--user", *args], timeout=20)


def apply_schedule(cfg: dict[str, Any], *, enable: bool = True, runner: Runner = run) -> tuple[bool, str]:
    write_units(cfg)
    reload = systemctl(["daemon-reload"], runner)
    if not reload.ok:
        return False, reload.stderr.strip() or "systemctl --user daemon-reload failed"
    if enable:
        enabled = systemctl(["enable", "--now", TIMER], runner)
        if not enabled.ok:
            return False, enabled.stderr.strip() or f"could not enable {TIMER}"
        from osu.state import load_state

        from osu.state import pause_is_active, save_state

        state = load_state()
        state["timers_enabled"] = True
        if state.get("phase") == "paused" and not pause_is_active(state):
            state["phase"] = "waiting" if state.get("retry_needed") else "idle"
            state["paused_until"] = ""
        save_state(state)
        sync_retry_timer(bool(state.get("retry_needed")) and not pause_is_active(state), runner)
    return True, "timer units updated from config"


def sync_retry_timer(needed: bool, runner: Runner = run) -> None:
    """Start the retry timer only while a deferred check or install still needs it."""
    from osu.state import load_state

    if needed and load_state().get("timers_enabled", True):
        systemctl(["enable", "--now", RETRY_TIMER], runner)
    else:
        systemctl(["disable", "--now", RETRY_TIMER], runner)


def disable_timers(runner: Runner = run) -> None:
    from osu.state import load_state, save_state

    state = load_state()
    state["timers_enabled"] = False
    save_state(state)
    for timer in (TIMER, RETRY_TIMER):
        systemctl(["disable", "--now", timer], runner)


def remove_units(runner: Runner = run) -> list[str]:
    leftover = []
    disable_timers(runner)
    for path in unit_paths().values():
        if not path.exists() and not path.is_symlink():
            continue
        if path.is_symlink() or not is_managed(path):
            leftover.append(str(path))
            continue
        path.unlink()
    systemctl(["daemon-reload"], runner)
    return leftover
