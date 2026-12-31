"""Detect an interrupted update and explain safe recovery. Never deletes the pacman lock."""

from __future__ import annotations

import os
import shlex
from pathlib import Path
from typing import Any, Callable

from osu.runner import Result, run

Runner = Callable[..., Result]

PACMAN_LOCK = Path("/var/lib/pacman/db.lck")
# Absolute, so a pgrep earlier on this user's PATH cannot report "not running".
PGREP = "/usr/bin/pgrep"
# Phases in which pacman may have touched the system. Seeing one on the next
# run means the process that set it is gone. "preparing" is not one of them:
# it covers the backup, before omarchy update starts.
UPDATE_PHASES = frozenset({"installing", "health"})


def pacman_lock() -> Path:
    return PACMAN_LOCK


def pacman_running(runner: Runner = run) -> bool:
    """True unless pgrep confirms no pacman runs. Fails closed: unknown counts as running."""
    try:
        result = runner([PGREP, "-x", "pacman"], timeout=5)
    except OSError:
        return True
    # pgrep exits 1 only when nothing matched. 2, 3, 124 (timeout), 127
    # (missing) and every other status say nothing, so the lock is not stale.
    return result.returncode != 1


def manual_lock_removal() -> str:
    return f"sudo rm -- {shlex.quote(str(pacman_lock()))}"


def lock_status(runner: Runner = run) -> dict[str, bool]:
    present = os.path.lexists(pacman_lock())
    running = pacman_running(runner) if present else False
    return {"lock_present": present, "pacman_running": running, "stale_lock": present and not running}


def detect(state: dict[str, Any], runner: Runner = run, *, update_running: bool = False) -> dict[str, Any]:
    """Describe leftover update state. update_running means this app's own lock is held."""
    lock = lock_status(runner)
    phase = str(state.get("phase") or "")
    stuck = ""
    if update_running:
        pass
    elif phase in UPDATE_PHASES:
        stuck = phase
    elif phase == "failed" and state.get("last_result") == "interrupted":
        # Already reported. Keep it until `recover` resets the state.
        stuck = str((state.get("recovery") or {}).get("stuck_phase") or "installing")
    steps: list[str] = []
    summary_bits: list[str] = []
    if lock["pacman_running"]:
        summary_bits.append("pacman is running or could not be verified.")
        steps.append("Wait for pacman to finish. Do not delete its lock while it may be running.")
    if stuck:
        summary_bits.append(f"The last update stopped while it was {stuck}.")
        steps.append("Run omarchy update again in a terminal to finish the full upgrade.")
        steps.append("Then check the package database with: pacman -Dk")
    if lock["stale_lock"]:
        summary_bits.append("A stale pacman lock is left over and no pacman is running.")
        steps.append(f"Remove the stale lock yourself: {manual_lock_removal()}")
    if stuck or lock["stale_lock"]:
        steps.append(
            "If the system misbehaves, roll back to Omarchy's pre-update snapshot: "
            "pick it from the Limine boot menu, or on systemd-boot run omarchy snapshot boot <N>. "
            "Full steps: omarchy-safe-update rollback"
        )
        steps.append("Reset this app's state with: omarchy-safe-update recover")
    detected = bool(stuck) or lock["stale_lock"]
    return {
        "detected": detected,
        "stuck_phase": stuck,
        **lock,
        "summary": " ".join(summary_bits),
        "steps": steps,
    }
