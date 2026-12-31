"""Detect an interrupted update and explain safe recovery. Never deletes the pacman lock."""

from __future__ import annotations

import os
from pathlib import Path
from typing import Any, Callable

from osu.runner import Result, run

Runner = Callable[..., Result]

DEFAULT_PACMAN_LOCK = "/var/lib/pacman/db.lck"
# Phases this app holds its own lock through. Seeing one on the next run means
# the process that set it is gone.
UPDATE_PHASES = frozenset({"preparing", "installing", "health"})


def pacman_lock() -> Path:
    return Path(os.environ.get("OSU_PACMAN_LOCK") or DEFAULT_PACMAN_LOCK)


def pacman_running(runner: Runner = run) -> bool:
    result = runner(["pgrep", "-x", "pacman"], timeout=5)
    return result.returncode == 0 and bool(result.stdout.strip())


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
        summary_bits.append("pacman is running right now.")
        steps.append("Wait for pacman to finish. Do not delete its lock while it runs.")
    if stuck:
        summary_bits.append(f"The last update stopped while it was {stuck}.")
        steps.append("Run omarchy update again in a terminal to finish the full upgrade.")
        steps.append("Then check the package database with: pacman -Dk")
    if lock["stale_lock"]:
        summary_bits.append("A stale pacman lock is left over and no pacman is running.")
        steps.append(f"Remove the stale lock yourself: sudo rm {pacman_lock()}")
    if stuck or lock["stale_lock"]:
        steps.append(
            "If the system misbehaves, reboot and pick the pre-update snapshot from the Limine boot menu."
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
