"""Omarchy's pre-update snapshot: check it is set up, then confirm it was taken.

`omarchy update` runs `omarchy-snapshot create` before it touches a package.
This app never creates a snapshot and never runs snapper as root. Before the
update it only checks that Omarchy's snapshot can work (snapper, its `root`
config, and omarchy-snapshot are present). After the update it compares the
root snapshot numbers it can read without sudo, and falls back to
Omarchy's own transcript, to say whether a new snapshot was taken.

Other snapshots can appear during the same update (snap-pac's pre and post
pair around each pacman transaction, timeline, or one made by hand), and they
may already hold package changes. Omarchy takes its snapshot before its first
package step, so only the earliest new snapshot can be its, and a number is
named only when that snapshot is known to be Omarchy's.
"""

from __future__ import annotations

import csv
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


# What a snapshot is, from snapper's own columns. omarchy-snapshot creates a
# "single" snapshot with the "number" cleanup; snap-pac's are "pre" and
# "post"; timeline and hand-made ones use another cleanup or none.
OMARCHY_KIND = "omarchy"
PACMAN_KIND = "pacman"
OTHER_KIND = "other"
UNKNOWN_KIND = ""


def _kind(kind: str, cleanup: str) -> str:
    if kind in {"pre", "post"}:
        return PACMAN_KIND
    if kind == "single" and cleanup == "number":
        return OMARCHY_KIND
    return OTHER_KIND


def _numbers_from_snapper(runner: Runner) -> dict[int, str] | None:
    if not which(SNAPPER):
        return None
    try:
        result = runner(
            [SNAPPER, "-c", SNAPPER_CONFIG, "--csvout", "list", "--columns", "number,type,cleanup"],
            timeout=15,
        )
    except OSError:
        return None
    if not result.ok:
        return None
    found: dict[int, str] = {}
    for row in csv.reader(result.stdout.splitlines()):
        number = _number(row[0].strip()) if row else None
        if number is None:
            continue
        if len(row) >= 3:
            found[number] = _kind(row[1].strip(), row[2].strip())
        else:
            found[number] = UNKNOWN_KIND
    return found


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
# before and after the update. snapper comes first: it alone tells Omarchy's
# snapshot from snap-pac's. "boot-entries" can lag behind snapper when
# omarchy-boot-sync is not in use, so it only ever confirms a new snapshot.
SOURCES = ("snapper", "snapshots-dir", "boot-entries")


Snapshots = dict[str, dict[int, str]]


def root_snapshots(runner: Runner = run) -> Snapshots:
    """Every root snapshot number per readable source, each with its kind.

    The kind is known only from snapper; other sources list numbers alone.
    """
    found: Snapshots = {}
    readers: dict[str, Callable[[], Any]] = {
        "snapshots-dir": lambda: _numbers_in_dir(SNAPSHOTS_DIR),
        "snapper": lambda: _numbers_from_snapper(runner),
        "boot-entries": _numbers_from_boot_entries,
    }
    for source in SOURCES:
        numbers = readers[source]()
        if numbers is None:
            continue
        found[source] = numbers if isinstance(numbers, dict) else dict.fromkeys(numbers, UNKNOWN_KIND)
    return found


def newest_snapshots(runner: Runner = run) -> dict[str, int]:
    """Newest root snapshot number per readable source; 0 when a source lists none."""
    return {source: max(numbers, default=0) for source, numbers in root_snapshots(runner).items()}


def _kinds(listed: Any) -> dict[int, str]:
    """A source's snapshots as {number: kind}; a plain list of numbers has unknown kinds."""
    if isinstance(listed, dict):
        return {int(number): str(kind) for number, kind in listed.items()}
    return dict.fromkeys((int(number) for number in listed), UNKNOWN_KIND)


def _reached_snapshot(transcript: dict[str, Any]) -> bool:
    """Omarchy's output shows it got to its snapshot step (it comes before every package step)."""
    return any(
        transcript.get(name)
        for name in ("snapshot_started", "snapshot_ok", "snapshot_boot_entry_failed", "package_step")
    )


def _seen_whole(transcript: dict[str, Any]) -> bool:
    """True when the start of the run's output (where omarchy-snapshot runs) was not lost.

    An unchanged/empty transcript (`""`) has transcript_read=True but carries
    no lines from this run, so only a transcript with actual output covers a
    truncated terminal tail.
    """
    if not transcript.get("terminal_truncated"):
        return True
    return bool(transcript.get("transcript_has_output"))


def _pre_update(
    new: dict[int, str], baseline: int, source: str, transcript: dict[str, Any]
) -> tuple[str, int | None, str]:
    """Find Omarchy's pre-update snapshot among the new ones.

    Returns (verdict, number, why): "named" with its number, "unclear" when
    one was taken but which is not safe to say, "unconfirmed" when nothing
    shows Omarchy reached its snapshot step, or "absent" when snapper's kinds
    show Omarchy took none. Omarchy snapshots before its first package step,
    so its snapshot is the earliest new one of Omarchy's kind, with no
    deleted-snapshot gap and no pacman snapshot before it.

    Every source requires Omarchy's output to show its snapshot step and not
    to have lost its beginning, so a snapshot created while this run stopped
    early is never claimed. Without kinds, a lone new snapshot is named only
    when it is the very next number after the baseline (snapper numbers each
    new snapshot one past the highest, so a gap means a snapshot from this run
    was already deleted and the survivor may be a later one). A boot entry is
    never named when Omarchy said its own snapshot got none: any new entry is
    another's.
    """
    numbers = sorted(new)
    has_kinds = any(kind != UNKNOWN_KIND for kind in new.values())
    if has_kinds and OMARCHY_KIND not in new.values():
        return "absent", None, ""
    if not _reached_snapshot(transcript) or not _seen_whole(transcript):
        return "unconfirmed", None, ""
    if has_kinds:
        expected = baseline + 1
        for number in numbers:
            if number != expected:
                return "unclear", None, f"snapshots after {baseline} were removed during the update"
            kind = new[number]
            if kind == OMARCHY_KIND:
                return "named", number, ""
            if kind == PACMAN_KIND:
                return "unclear", None, "a pacman snapshot was taken before it"
            if kind == UNKNOWN_KIND:
                return "unclear", None, "an earlier snapshot's type could not be read"
            expected += 1
    if source == "boot-entries" and transcript.get("snapshot_boot_entry_failed"):
        return "unclear", None, "its boot entry could not be built, so the new boot entries are other snapshots"
    if len(numbers) == 1:
        if numbers[0] != baseline + 1:
            return "unclear", None, f"snapshots after {baseline} were removed during the update"
        return "named", numbers[0], ""
    return "unclear", None, f"{len(numbers)} new snapshots appeared during the update"


def verify_taken(
    before: dict[str, Any],
    after: dict[str, Any],
    transcript: dict[str, Any] | None = None,
    *,
    configured: bool = True,
) -> dict[str, Any]:
    """Say whether Omarchy took a new root snapshot during this update.

    before and after map each source to its snapshot numbers (a list, or
    {number: kind}). Returns {status, taken, number, source, detail}. status
    is "taken", "not_taken", or "unknown". Never claims a snapshot it cannot
    see, and never names a snapshot that may have been taken after packages
    changed. When Snapper was not set up before the update, no evidence means
    none was taken.
    """
    transcript = transcript or {}
    # Omarchy said it went on without a snapshot (and not merely that the
    # boot entry of one it took failed): any new snapshot is someone else's.
    skipped = bool(transcript.get("snapshot_failed")) and not transcript.get("snapshot_boot_entry_failed")
    for source in SOURCES:
        if source not in before or source not in after:
            continue
        old = _kinds(before[source])
        baseline = max(old, default=0)
        new = {number: kind for number, kind in _kinds(after[source]).items() if number > baseline}
        if new:
            verdict, number, why = _pre_update(new, baseline, source, transcript)
            if verdict == "unconfirmed" and not skipped:
                return {
                    "status": "unknown",
                    "taken": False,
                    "number": None,
                    "source": source,
                    "detail": (
                        "A new snapshot appeared during the update, but this app could not confirm that "
                        "Omarchy took it before packages changed. Check: omarchy snapshot list"
                    ),
                }
            if skipped or verdict == "absent":
                return {
                    "status": "not_taken",
                    "taken": False,
                    "number": None,
                    "source": source,
                    "detail": (
                        "Omarchy did not take a snapshot before the update. Other snapshots taken during it "
                        "may already include package changes, so none is offered for rollback."
                    ),
                }
            if number is not None:
                detail = f"Omarchy took snapshot {number} before the update."
            else:
                detail = (
                    f"Omarchy took a snapshot before the update, but this app cannot tell which one: {why}. "
                    "Find it with: omarchy snapshot list"
                )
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
