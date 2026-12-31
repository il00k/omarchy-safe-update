"""Detect Omarchy snapshot support. Creating a snapshot stays inside omarchy update."""

from __future__ import annotations

from typing import Callable

from osu.runner import Result, run, which

Runner = Callable[..., Result]


def snapshot_support(runner: Runner = run) -> tuple[bool, str]:
    if not which("snapper"):
        return False, "Snapper is not installed, so Omarchy cannot take a system snapshot."
    if which("omarchy-snapshot") or which("omarchy"):
        result = runner(["snapper", "--csvout", "list-configs"], timeout=15)
        if result.returncode == 0:
            lines = [line for line in result.stdout.splitlines() if line.strip()]
            if len(lines) <= 1:
                return False, "Snapper is installed but has no snapshot configs."
            return True, "Snapshot support is available."
        # Listing configs often needs root. Presence of snapper + omarchy is enough
        # to proceed; omarchy update itself creates the snapshot after sudo.
        return True, "Snapper is installed. Omarchy will create the snapshot during the update."
    return False, "Omarchy snapshot tools were not found."


def rollback_instructions() -> str:
    return (
        "To roll the system back, use Omarchy's own snapshot tools.\n"
        "  New installs: Super+Space, then System > Snapshots, and pick the snapshot from before the update.\n"
        "  Or hold Space while the machine starts and choose that snapshot.\n"
        "  Older Limine installs: press a key as Limine starts and pick the snapshot.\n"
        "A restore brings back the system, not your home folder. Restore ~/.config from the matching backup if needed:\n"
        "  omarchy-safe-update restore-config\n"
        "Then, if the snapshot looks right, make it the system with Omarchy's restore action."
    )
