"""Pre-flight checks that must pass before any download or install."""

from __future__ import annotations

import errno
import fcntl
import os
import stat
from pathlib import Path
from typing import Any, Callable

from osu import conditions, recovery, snapshot
from osu.runner import Result, run, which

Runner = Callable[..., Result]

DEFAULT_MIN_BATTERY = 30
# The filesystem the free-space check measures. Tests patch it.
DISK_PATH = "/"
# Omarchy's own free-space gate, run read-only when installed. Tests patch it.
FREE_SPACE_COMMAND = "omarchy-update-requires-free-space"
UPDATE_LOCK_NAME = "omarchy-update.lock"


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


def _force() -> bool:
    return os.environ.get("OMARCHY_UPDATE_FORCE", "0") == "1"


def check_disk(cfg: dict[str, Any], disk_path: str, runner: Runner = run) -> dict[str, Any]:
    if _force():
        return _check(
            "disk",
            True,
            "OMARCHY_UPDATE_FORCE=1 is set, so the free-space checks are skipped, as omarchy update skips its own",
        )
    found = which(FREE_SPACE_COMMAND)
    if found:
        # omarchy update stops at this same gate before it does anything.
        result = runner([found], timeout=15)
        if result.returncode == 1:
            return _check(
                "disk",
                False,
                "Omarchy's update needs at least 10 GiB free on /; free up space first",
            )
    minimum = float(cfg["disk"]["min_free_gb"])
    try:
        free = conditions.disk_free_gb(disk_path)
    except OSError as exc:
        return _check("disk", False, f"free space could not be read ({exc})")
    if free >= minimum:
        return _check("disk", True, f"{free:.1f} GB free (needs {minimum:g} GB)")
    return _check("disk", False, f"only {free:.1f} GB free; free up space to {minimum:g} GB")


def update_lock_paths() -> list[Path]:
    """Where omarchy-update-lock keeps its flock: ${XDG_RUNTIME_DIR:-/tmp/omarchy-$EUID}.

    Both places are checked, because this app may run without the same
    XDG_RUNTIME_DIR as the terminal that started omarchy update.
    """
    uid = os.geteuid()
    runtime = os.environ.get("XDG_RUNTIME_DIR") or ""
    paths = []
    if runtime.startswith("/"):
        paths.append(Path(runtime) / UPDATE_LOCK_NAME)
    paths.append(Path(f"/run/user/{uid}") / UPDATE_LOCK_NAME)
    paths.append(Path(f"/tmp/omarchy-{uid}") / UPDATE_LOCK_NAME)
    return list(dict.fromkeys(paths))


def _private_dir(st: os.stat_result) -> bool:
    """Like omarchy-update-lock: a real directory this user owns with mode 700.

    Anyone can create /tmp/omarchy-<uid>, so a lock there that another user
    planted must not be able to hold this app's update back.
    """
    return stat.S_ISDIR(st.st_mode) and st.st_uid == os.geteuid() and stat.S_IMODE(st.st_mode) == 0o700


def _lock_state(path: Path) -> str:
    """"free", "held", "unsafe", or "unknown" for one lock file. Never creates or truncates it.

    The folder is opened once and the lock is opened relative to that
    descriptor, so the folder that was checked is the folder that is read,
    even if its path is swapped for a symlink in between.
    """
    try:
        seen = path.parent.lstat()
    except OSError:
        seen = None
    if seen is None or not _private_dir(seen):
        # Missing, a symlink, someone else's, or too open. omarchy-update-lock
        # refuses such a folder too, so no update can hold a lock there.
        return "free"
    dir_flags = os.O_RDONLY | os.O_DIRECTORY | os.O_CLOEXEC | getattr(os, "O_NOFOLLOW", 0)
    try:
        dir_fd = os.open(path.parent, dir_flags)
    except OSError:
        # A private folder that cannot be opened: fail closed rather than guess.
        return "unknown"
    try:
        try:
            opened = os.fstat(dir_fd)
        except OSError:
            return "unknown"
        if not _private_dir(opened) or (opened.st_dev, opened.st_ino) != (seen.st_dev, seen.st_ino):
            # Swapped between the check and the open.
            return "unknown"
        flags = os.O_RDONLY | os.O_CLOEXEC | os.O_NONBLOCK | getattr(os, "O_NOFOLLOW", 0)
        try:
            fd = os.open(path.name, flags, dir_fd=dir_fd)
        except FileNotFoundError:
            return "free"
        except OSError as exc:
            if exc.errno == errno.ELOOP:
                # omarchy-update-lock refuses a symlinked lock, so the update would not start.
                return "unsafe"
            # It exists but cannot be checked: fail closed rather than guess.
            return "unknown"
    finally:
        os.close(dir_fd)
    try:
        if not stat.S_ISREG(os.fstat(fd).st_mode):
            return "unsafe"
        try:
            fcntl.flock(fd, fcntl.LOCK_SH | fcntl.LOCK_NB)
        except BlockingIOError:
            return "held"
        except OSError:
            return "unknown"
        fcntl.flock(fd, fcntl.LOCK_UN)
        return "free"
    finally:
        os.close(fd)


def check_update_lock() -> dict[str, Any]:
    for path in update_lock_paths():
        state = _lock_state(path)
        if state == "held":
            return _check(
                "omarchy_update_lock",
                False,
                "an Omarchy update is already running; wait for it to finish",
            )
        if state == "unknown":
            return _check(
                "omarchy_update_lock",
                False,
                f"{path} exists but could not be checked; make sure no Omarchy update is running",
            )
        if state == "unsafe":
            return _check(
                "omarchy_update_lock",
                False,
                f"{path} is not a regular file, so omarchy update would refuse to start; remove it",
            )
    return _check("omarchy_update_lock", True, "no other Omarchy update is running")


def check_snapshot(cfg: dict[str, Any]) -> dict[str, Any]:
    """Never blocks a check or download. With require_snapshot the install stops later."""
    plan = snapshot.snapshot_plan()
    if plan["configured"]:
        return _check("snapshot", True, plan["detail"])
    detail = plan["detail"]
    if cfg["backup"].get("require_snapshot"):
        detail += " The install stays stopped while backup.require_snapshot = true."
    return _check("snapshot", False, detail, blocking=False)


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


def run_preflight(
    cfg: dict[str, Any],
    *,
    runner: Runner = run,
    sys_root: Path | None = None,
    disk_path: str | None = None,
) -> list[dict[str, Any]]:
    return [
        check_power(cfg, sys_root),
        check_disk(cfg, disk_path or DISK_PATH, runner),
        check_update_lock(),
        check_pacman_lock(runner),
        check_snapshot(cfg),
    ]


def blocking_reasons(results: list[dict[str, Any]]) -> list[str]:
    return [item["detail"] for item in results if item["blocking"]]
