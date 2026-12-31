"""Manage systemd user units. Never overwrite a unit file this app does not own."""

from __future__ import annotations

import os
import re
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


def _unit_line_safe(value: str) -> bool:
    """A newline or control character would let a value add its own unit directives."""
    return bool(value) and not any(char < " " or char >= "\x7f" for char in value)


# A positive allowlist. systemd splits ExecStart on whitespace, reads quotes,
# backslashes, % specifiers and $ variables itself, and a leading @ - + ! : or |
# changes how it runs the command. Only a plain path or name, starting with /
# or a letter or digit, is written as-is.
EXEC_SAFE_RE = re.compile(r"[A-Za-z0-9/][A-Za-z0-9._/+-]*")


def _executable_safe(value: str) -> bool:
    """True only for a path systemd would run exactly as written, with no prefix."""
    return _unit_line_safe(value) and EXEC_SAFE_RE.fullmatch(value) is not None


def executable() -> str:
    override = os.environ.get("OSU_EXECUTABLE")
    if override and _executable_safe(override):
        return override
    candidate = user_bin() / "omarchy-safe-update"
    if candidate.exists():
        return str(candidate)
    return "omarchy-safe-update"


def render_units(cfg: dict[str, Any]) -> dict[str, str]:
    exe = executable()
    if not _executable_safe(exe):
        raise ValueError("the omarchy-safe-update path contains characters a unit file cannot hold safely")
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


def timers_allowed() -> bool:
    from osu.paths import timers_disabled_flag

    return not timers_disabled_flag().exists()


def snapshot_units() -> dict[str, str | None]:
    saved: dict[str, str | None] = {}
    for name, path in unit_paths().items():
        if path.is_file() and not path.is_symlink():
            saved[name] = path.read_text(encoding="utf-8")
        else:
            saved[name] = None
    return saved


def restore_units(saved: dict[str, str | None]) -> None:
    for name, path in unit_paths().items():
        text = saved.get(name)
        if text is None:
            if path.is_file() and is_managed(path):
                path.unlink(missing_ok=True)
            continue
        if path.exists() and not is_managed(path):
            continue
        write_text(path, text, mode=0o644)
    systemctl(["daemon-reload"])


def schedule_differs(cfg: dict[str, Any]) -> bool:
    """True when the managed timer file does not match the saved schedule."""
    path = unit_paths()[TIMER]
    if not path.is_file() or not is_managed(path):
        return True
    wanted = f"OnCalendar={cfg['schedule']['on_calendar']}"
    try:
        return wanted not in path.read_text(encoding="utf-8").splitlines()
    except OSError:
        return True


def apply_schedule(cfg: dict[str, Any], *, enable: bool = True, runner: Runner = run) -> tuple[bool, str]:
    write_units(cfg)
    reload = systemctl(["daemon-reload"], runner)
    if not reload.ok:
        return False, reload.stderr.strip() or "systemctl --user daemon-reload failed"
    if enable:
        from osu.flow import clear_expired_pause
        from osu.paths import timers_disabled_flag
        from osu.state import exclusive_lock, load_state, pause_is_active, save_state

        try:
            with exclusive_lock():
                state = clear_expired_pause(load_state())
                retry_needed = bool(state.get("retry_needed")) and not pause_is_active(state)
        except TimeoutError:
            return False, "another omarchy-safe-update run is in progress"
        enabled = systemctl(["enable", "--now", TIMER], runner)
        if not enabled.ok:
            return False, enabled.stderr.strip() or f"could not enable {TIMER}"
        try:
            with exclusive_lock():
                state = load_state()
                state["timers_enabled"] = True
                save_state(state)
                timers_disabled_flag().unlink(missing_ok=True)
        except TimeoutError:
            if not timers_allowed():
                systemctl(["disable", "--now", TIMER], runner)
                systemctl(["disable", "--now", RETRY_TIMER], runner)
            return False, "another omarchy-safe-update run is in progress"
        sync_retry_timer(retry_needed, runner)
    return True, "timer units updated from config"


def sync_retry_timer(needed: bool, runner: Runner = run) -> None:
    """Start the retry timer only while a deferred check or install still needs it."""
    if needed and timers_allowed():
        systemctl(["enable", "--now", RETRY_TIMER], runner)
    else:
        systemctl(["disable", "--now", RETRY_TIMER], runner)


def disable_timers(runner: Runner = run) -> None:
    from osu.paths import ensure_private_dir, state_dir, timers_disabled_flag

    ensure_private_dir(state_dir())
    write_text(timers_disabled_flag(), "disabled\n")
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
