"""Pre-update snapshot strategy.

Omarchy's own `omarchy update` takes a snapper snapshot when it can. This module
checks that it will, and only when it will not does it create one itself, inside
the update step the user already approved.
"""

from __future__ import annotations

import os
from pathlib import Path
from typing import Any, Callable

from osu.runner import Result, run, run_passthrough, which

Runner = Callable[..., Result]

SNAPPER_CONFIG = "root"
SNAPSHOT_DESCRIPTION = "omarchy-safe-update pre-update"
# Every element is a constant. `snapper` is resolved by sudo's secure_path,
# never by this user's PATH, so no user-controlled path reaches sudo.
CREATE_ARGV = (
    "sudo",
    "snapper",
    "-c",
    SNAPPER_CONFIG,
    "create",
    "--type",
    "single",
    "--cleanup-algorithm",
    "number",
    "--print-number",
    "--description",
    SNAPSHOT_DESCRIPTION,
)
MAX_SCRIPT_BYTES = 512 * 1024


def _snapper_config_dir() -> Path:
    return Path(os.environ.get("OSU_SNAPPER_CONFIG_DIR") or "/etc/snapper/configs")


def _hook_dirs() -> list[Path]:
    override = os.environ.get("OSU_ALPM_HOOK_DIRS")
    if override:
        return [Path(part) for part in override.split(":") if part]
    return [Path("/usr/share/libalpm/hooks"), Path("/etc/pacman.d/hooks")]


def omarchy_update_mentions(needle: str) -> bool:
    """True when the omarchy update script on this machine contains needle."""
    found = os.environ.get("OSU_OMARCHY_UPDATE") or which("omarchy-update")
    if not found:
        return False
    try:
        with open(found, "rb") as handle:
            text = handle.read(MAX_SCRIPT_BYTES).decode("utf-8", "replace")
    except OSError:
        return False
    return needle in text


def omarchy_takes_snapshot() -> bool:
    return bool(which("omarchy-snapshot")) and omarchy_update_mentions("omarchy-snapshot create")


def pacman_hook_takes_snapshot() -> bool:
    for folder in _hook_dirs():
        try:
            names = [entry.name for entry in folder.iterdir()]
        except OSError:
            continue
        if any("snap-pac" in name for name in names):
            return True
    return False


def detect_strategy() -> dict[str, Any]:
    """Return {strategy, ok, detail}. strategy names who takes the snapshot."""
    if not which("snapper"):
        return {
            "strategy": "unavailable",
            "ok": False,
            "detail": "Snapper is not installed, so no system snapshot can be taken.",
        }
    if not (_snapper_config_dir() / SNAPPER_CONFIG).is_file():
        return {
            "strategy": "unavailable",
            "ok": False,
            "detail": f"Snapper has no '{SNAPPER_CONFIG}' config, so a snapshot would capture nothing.",
        }
    if omarchy_takes_snapshot():
        return {
            "strategy": "omarchy-managed",
            "ok": True,
            "detail": "Omarchy takes the pre-update snapshot itself. This app will not take a second one.",
        }
    if pacman_hook_takes_snapshot():
        return {
            "strategy": "pacman-hook",
            "ok": True,
            "detail": "A snap-pac pacman hook takes the pre-update snapshot.",
        }
    return {
        "strategy": "osu-managed",
        "ok": True,
        "detail": "Omarchy does not take a snapshot here, so this app takes one before the update.",
    }


def create_snapshot() -> tuple[bool, str]:
    """Create the snapshot in the approved terminal. Any failure must stop the update."""
    printed: list[str] = []
    try:
        code = run_passthrough(list(CREATE_ARGV), on_line=printed.append)
    except OSError as exc:
        return False, f"Could not start snapper: {exc}"
    if code != 0:
        return False, f"snapper exited with status {code}; the snapshot was not taken."
    numbers = [line.strip() for line in printed if line.strip().isdigit()]
    if not numbers:
        return False, "snapper did not report a snapshot number, so the snapshot is not verified."
    return True, f"Took snapshot {numbers[-1]}."


def rollback_instructions() -> str:
    return (
        "To roll the system back to the snapshot from before the update:\n"
        "  From the Limine boot menu: reboot, open the Snapshots entry in the Limine menu,\n"
        "  and pick the snapshot from before the update. Once it boots and looks right,\n"
        "  make it permanent with: omarchy snapshot restore\n"
        "  From Omarchy: Super+Space, then System > Snapshots, and pick that snapshot.\n"
        "A snapshot restores the system, not your home folder. Restore ~/.config from the matching backup if needed:\n"
        "  omarchy-safe-update restore-config"
    )
