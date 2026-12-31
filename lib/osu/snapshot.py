"""Omarchy's pre-update snapshot: check it is set up, then confirm it was taken.

`omarchy update` runs `omarchy-snapshot create` before it touches a package.
This app never creates a snapshot and never runs snapper as root. Before the
update it only checks that Omarchy's snapshot can work (snapper, its `root`
config, and omarchy-snapshot are present). After the update it compares the
newest root snapshot number it can read without sudo, and falls back to
Omarchy's own transcript, to say whether a new snapshot was taken.
"""

from __future__ import annotations

import os
from pathlib import Path
from typing import Any, Callable

from osu.runner import Result, run, which

Runner = Callable[..., Result]

SNAPPER = "/usr/bin/snapper"
SNAPPER_CONFIG = "root"
SNAPPER_CONFIG_DIR = Path("/etc/snapper/configs")
OMARCHY_SNAPSHOT = "omarchy-snapshot"
# Read-only places that list root snapshots. /.snapshots is usually root-only
# and `snapper list` needs ALLOW_USERS, so on most machines only the boot
# entries Omarchy keeps for systemd-boot are readable. Tests patch these.
SNAPSHOTS_DIR = Path("/.snapshots")
BOOT_STORE = Path("/var/lib/omarchy/boot")
SYSTEMD_BOOT_MARKER = Path("/usr/lib/snapper/plugins/20-omarchy-boot")
MAX_ENTRIES_BYTES = 256 * 1024
MAX_STATE_BYTES = 16 * 1024
CONFIGURE_HINT = (
    'sudo bash -euo pipefail "${OMARCHY_PATH:-/usr/share/omarchy}/install/config/snapper.sh"'
)


def snapshot_plan() -> dict[str, Any]:
    """Return {strategy, configured, detail} without running anything as root.

    strategy is "omarchy" when Omarchy's own snapshot can be taken, and
    "unavailable" when Snapper or omarchy-snapshot is missing.
    """
    problems: list[str] = []
    snapper_present = bool(which(SNAPPER))
    if not snapper_present:
        problems.append(f"Snapper is not installed ({SNAPPER} is missing)")
    elif not (SNAPPER_CONFIG_DIR / SNAPPER_CONFIG).is_file():
        problems.append(f"Snapper has no '{SNAPPER_CONFIG}' config ({SNAPPER_CONFIG_DIR / SNAPPER_CONFIG} is missing)")
    if not which(OMARCHY_SNAPSHOT):
        problems.append("omarchy-snapshot is not on PATH")
    if not problems:
        return {"strategy": "omarchy", "configured": True, "detail": "Omarchy will snapshot first."}
    steps = []
    if not snapper_present:
        steps.append("install it with: sudo pacman -S snapper")
    steps.append(f"set it up with: {CONFIGURE_HINT}")
    detail = (
        "Snapper isn't configured: " + "; ".join(problems) + ". "
        "Omarchy's update would run without a snapshot to roll back to. "
        "To fix it, " + ", then ".join(steps) + "."
    )
    return {"strategy": "unavailable", "configured": False, "detail": detail}


def _number(word: str) -> int | None:
    """A positive snapshot number from ASCII digits only.

    str.isdigit() also accepts superscripts like "²", which int() rejects.
    """
    if word.isascii() and word.isdigit() and int(word) > 0:
        return int(word)
    return None


def _numbers_in_dir(folder: Path) -> list[int] | None:
    try:
        names = os.listdir(folder)
    except OSError:
        return None
    return [number for number in map(_number, names) if number is not None]


def _numbers_from_snapper(runner: Runner) -> list[int] | None:
    if not which(SNAPPER):
        return None
    try:
        result = runner(
            [SNAPPER, "-c", SNAPPER_CONFIG, "--csvout", "list", "--columns", "number"],
            timeout=15,
        )
    except OSError:
        return None
    if not result.ok:
        return None
    numbers = []
    for line in result.stdout.splitlines():
        number = _number(line.strip())
        if number is not None:
            numbers.append(number)
    return numbers


def _read_small(path: Path, limit: int) -> str | None:
    try:
        fd = os.open(path, os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0))
    except OSError:
        return None
    try:
        with os.fdopen(fd, "rb") as handle:
            data = handle.read(limit + 1)
    except OSError:
        return None
    if len(data) > limit:
        return None
    return data.decode("utf-8", "replace")


def _numbers_from_boot_entries() -> list[int] | None:
    text = _read_small(BOOT_STORE / "entries", MAX_ENTRIES_BYTES)
    if text is None:
        return None
    numbers = []
    for line in text.splitlines():
        first = line.split("\t", 1)[0]
        number = _number(first[len("snapshot-") :]) if first.startswith("snapshot-") else None
        if number is not None:
            numbers.append(number)
    return numbers


# Sources in order of trust. A source only counts when it can be read both
# before and after the update. "boot-entries" can lag behind snapper when
# omarchy-boot-sync is not in use, so it only ever confirms a new snapshot.
SOURCES = ("snapshots-dir", "snapper", "boot-entries")


def newest_snapshots(runner: Runner = run) -> dict[str, int]:
    """Newest root snapshot number per readable source; 0 when a source lists none."""
    found: dict[str, int] = {}
    readers = {
        "snapshots-dir": lambda: _numbers_in_dir(SNAPSHOTS_DIR),
        "snapper": lambda: _numbers_from_snapper(runner),
        "boot-entries": _numbers_from_boot_entries,
    }
    for source in SOURCES:
        numbers = readers[source]()
        if numbers is not None:
            found[source] = max(numbers, default=0)
    return found


def verify_taken(
    before: dict[str, int],
    after: dict[str, int],
    transcript: dict[str, Any] | None = None,
    *,
    configured: bool = True,
) -> dict[str, Any]:
    """Say whether Omarchy took a new root snapshot during this update.

    Returns {status, taken, number, source, detail}. status is "taken",
    "not_taken", or "unknown". Never claims a snapshot it cannot see. When
    Snapper was not set up before the update, no evidence means none was taken.
    """
    transcript = transcript or {}
    for source in SOURCES:
        if source not in before or source not in after:
            continue
        if after[source] > before[source]:
            number = after[source]
            detail = f"Omarchy took snapshot {number} before the update."
            if transcript.get("snapshot_boot_entry_failed"):
                detail += " Its boot menu entry could not be built, so it may not show in the boot menu."
            return {
                "status": "taken",
                "taken": True,
                "number": number,
                "source": source,
                "detail": detail,
            }
        if source != "boot-entries":
            return {
                "status": "not_taken",
                "taken": False,
                "number": None,
                "source": source,
                "detail": "Omarchy did not take a new root snapshot during this update.",
            }
    if transcript.get("snapshot_boot_entry_failed"):
        return {
            "status": "taken",
            "taken": True,
            "number": None,
            "source": "transcript",
            "detail": (
                "Omarchy took a snapshot before the update, but its boot menu entry could not be built. "
                "Find it with: omarchy snapshot list"
            ),
        }
    if transcript.get("snapshot_failed"):
        return {
            "status": "not_taken",
            "taken": False,
            "number": None,
            "source": "transcript",
            "detail": "Omarchy reported that it continued the update without a snapshot.",
        }
    if transcript.get("snapshot_ok"):
        return {
            "status": "taken",
            "taken": True,
            "number": None,
            "source": "transcript",
            "detail": "Omarchy reported a new snapshot before the update; its number could not be read without sudo.",
        }
    if not configured:
        return {
            "status": "not_taken",
            "taken": False,
            "number": None,
            "source": "plan",
            "detail": "Snapper isn't configured, so Omarchy could not take a snapshot.",
        }
    return {
        "status": "unknown",
        "taken": False,
        "number": None,
        "source": "",
        "detail": "This app could not confirm whether Omarchy took a snapshot. Check the boot menu's snapshot list.",
    }


def boot_backend() -> str:
    """Best read-only guess at the boot loader: "systemd-boot", "limine", or ""."""
    text = _read_small(BOOT_STORE / "state", MAX_STATE_BYTES) or ""
    values = dict(line.split("=", 1) for line in text.splitlines() if "=" in line)
    if values.get("backend") == "systemd-boot" and values.get("phase") in {"active", "promoted"}:
        return "systemd-boot"
    if values.get("phase") in {"staged", "trial", "trial-failed"}:
        return "limine"
    if SYSTEMD_BOOT_MARKER.is_file():
        return "systemd-boot"
    if which("limine-snapper-restore") or which("limine-entry-tool"):
        return "limine"
    return ""


def rollback_instructions(number: int | None = None, backend: str | None = None) -> str:
    """Both boot loaders Omarchy supports, the detected one first."""
    backend = boot_backend() if backend is None else backend
    target = str(number) if number else "<N>"
    which_one = f"snapshot {number}" if number else "the snapshot from before the update"
    limine = (
        "  Limine: reboot, open Snapshots in the Limine boot menu, and pick "
        f"{which_one}. Once it boots and looks right, make it permanent with: omarchy snapshot restore"
    )
    systemd_boot = (
        f"  systemd-boot: boot it once with: omarchy snapshot boot {target}\n"
        f"    Once it looks right, make it permanent with: omarchy snapshot restore {target}"
    )
    ordered = [systemd_boot, limine] if backend == "systemd-boot" else [limine, systemd_boot]
    lines = ["To roll the system back to the snapshot Omarchy took before the update:", *ordered]
    if not number:
        lines.append("  List snapshots with: omarchy snapshot list")
    lines.append("  From Omarchy: Super+Space, then System > Snapshots.")
    lines.append(
        "A snapshot restores the system, not your home folder. Restore ~/.config from the matching backup if needed:"
    )
    lines.append("  omarchy-safe-update restore-config")
    return "\n".join(lines)


def rollback_note(number: int | None = None, backend: str | None = None) -> str:
    """One line for the status detail; the full steps are in `omarchy-safe-update rollback`."""
    backend = boot_backend() if backend is None else backend
    target = str(number) if number else "<N>"
    if backend == "systemd-boot":
        how = f"omarchy snapshot boot {target}, then omarchy snapshot restore {target}"
    else:
        how = "the Limine boot menu's Snapshots entry, then omarchy snapshot restore"
    return f"Rollback: {how} (Limine and systemd-boot steps: omarchy-safe-update rollback)."
