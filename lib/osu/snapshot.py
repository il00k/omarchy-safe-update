"""Pre-update snapshot strategy.

Omarchy's own `omarchy update` tries to take a snapper snapshot, but it carries
on when that fails, so it can never stand in for the snapshot this app requires.
Only a verified, active snap-pac PreTransaction pacman hook (which aborts the
transaction when its snapshot fails) lets this app skip its own snapper call.
Everything else takes the snapshot here, inside the update step the user
already approved, and stops the update if it fails.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from osu.runner import run_passthrough, which

SNAPPER_CONFIG = "root"
SNAPSHOT_DESCRIPTION = "omarchy-safe-update pre-update"
# Every element is a constant and sudo is an absolute path. `snapper` is then
# resolved by sudo's secure_path, never by this user's PATH.
CREATE_ARGV = (
    "/usr/bin/sudo",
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
MAX_HOOK_BYTES = 64 * 1024
SNAPPER_CONFIG_DIR = Path("/etc/snapper/configs")
PACMAN_CONF = Path("/etc/pacman.conf")
MAX_CONF_BYTES = 256 * 1024
SYSTEM_HOOK_DIR = Path("/usr/share/libalpm/hooks")
DEFAULT_HOOK_DIR = Path("/etc/pacman.d/hooks")


def omarchy_update_script() -> str | None:
    return which("omarchy-update")


def omarchy_update_mentions(needle: str) -> bool:
    """True when a non-comment line of the omarchy update script contains needle."""
    found = omarchy_update_script()
    if not found:
        return False
    try:
        with open(found, "rb") as handle:
            text = handle.read(MAX_SCRIPT_BYTES).decode("utf-8", "replace")
    except OSError:
        return False
    return any(needle in line for line in _code_lines(text, "#"))


def omarchy_tries_snapshot() -> bool:
    """Advisory only: Omarchy's update continues even when its snapshot fails."""
    return bool(which("omarchy-snapshot")) and omarchy_update_mentions("omarchy-snapshot create")


def _code_lines(text: str, comment: str) -> list[str]:
    lines = []
    for raw in text.splitlines():
        line = raw.strip()
        if line and not line.startswith(comment):
            lines.append(line)
    return lines


class HookDirsUnknown(Exception):
    """pacman's hook folders cannot be worked out for certain."""


def _last_wins(folders: list[Path]) -> tuple[Path, ...]:
    """Drop repeats, keeping each folder at its last position, as pacman-conf does."""
    return tuple(reversed(dict.fromkeys(reversed(folders))))


def hook_dirs(conf: Path | None = None) -> tuple[Path, ...]:
    """Hook folders in pacman's precedence order, lowest first.

    pacman always reads the packaged hooks first, then every HookDir from
    pacman.conf's [options] in order (or /etc/pacman.d/hooks when none is
    set). A later folder's hook replaces an earlier one of the same name.

    Raises HookDirsUnknown when [options] pulls in another file with Include,
    or pacman.conf exists but cannot be read: that file could set HookDir.
    """
    path = conf or PACMAN_CONF
    configured: list[Path] = []
    try:
        with open(path, "rb") as handle:
            text = handle.read(MAX_CONF_BYTES).decode("utf-8", "replace")
    except FileNotFoundError:
        text = ""
    except OSError as exc:
        raise HookDirsUnknown(f"{path} could not be read ({exc})") from exc
    section = ""
    for line in _code_lines(text, "#"):
        if line.startswith("[") and line.endswith("]"):
            section = line[1:-1].strip()
            continue
        if section != "options" or "=" not in line:
            continue
        key, value = (part.strip() for part in line.split("=", 1))
        if key == "Include":
            raise HookDirsUnknown("pacman.conf's [options] includes another file")
        if key == "HookDir":
            for word in value.split():
                if word.startswith("/"):
                    configured.append(Path(word))
    return _last_wins([SYSTEM_HOOK_DIR, *(configured or [DEFAULT_HOOK_DIR])])


def effective_hooks(folders: tuple[Path, ...] | None = None) -> dict[str, Path]:
    """Hook files pacman would load, by file name, later folders overriding earlier ones.

    Fails closed: returns {} when the folders are unknown or one exists but
    cannot be listed, since an unread folder could mask the snap-pac hook.
    Then detect_strategy() takes this app's own snapshot.
    """
    if folders is None:
        try:
            folders = hook_dirs()
        except HookDirsUnknown:
            return {}
    hooks: dict[str, Path] = {}
    for folder in folders:
        try:
            entries = sorted(folder.iterdir())
        except FileNotFoundError:
            continue
        except OSError:
            return {}
        for entry in entries:
            if entry.name.endswith(".hook"):
                hooks[entry.name] = entry
    return hooks


def _hook_text(path: Path) -> str:
    """Read a hook, or return "" when pacman would treat it as masked or empty."""
    try:
        resolved = path.resolve(strict=True)
    except (OSError, RuntimeError):
        return ""
    if resolved == Path("/dev/null") or not resolved.is_file():
        return ""
    try:
        with open(resolved, "rb") as handle:
            data = handle.read(MAX_HOOK_BYTES)
    except OSError:
        return ""
    return data.decode("utf-8", "replace")


def _invokes_snap_pac_pre(value: str) -> bool:
    """True only when the Exec program itself is snap-pac and its first argument is `pre`.

    pacman splits Exec into argv on whitespace. A wrapper such as
    `/usr/bin/echo snap-pac pre` or `/bin/sh -c ...` does not count.
    """
    words = value.split()
    return len(words) >= 2 and words[0].rsplit("/", 1)[-1] == "snap-pac" and words[1] == "pre"


def _covers_every_upgrade(trigger: dict[str, list[str]]) -> bool:
    targets = trigger.get("Target", [])
    if any(target.startswith("!") for target in targets):
        # A negated target excludes packages, so some upgrades skip the snapshot.
        return False
    return (
        trigger.get("Type", [""])[-1] == "Package"
        and "Upgrade" in trigger.get("Operation", [])
        and "*" in targets
    )


def _is_snap_pac_pre_hook(text: str) -> bool:
    """True only for a hook that snapshots before every package upgrade and aborts on failure.

    Anything less (a missing AbortOnFail, a narrower trigger, a post-only
    Exec) means a failed snapshot would not stop the upgrade, so this app
    must take the snapshot itself.
    """
    section = ""
    triggers: list[dict[str, list[str]]] = []
    action: dict[str, str] = {}
    abort_on_fail = False
    for line in _code_lines(text, "#"):
        if line.startswith("[") and line.endswith("]"):
            section = line[1:-1].strip()
            if section == "Trigger":
                triggers.append({})
            continue
        if "=" in line:
            key, value = (part.strip() for part in line.split("=", 1))
        else:
            key, value = line.strip(), None
        if section == "Trigger" and value is not None:
            triggers[-1].setdefault(key, []).append(value)
        elif section == "Action":
            if value is None:
                abort_on_fail = abort_on_fail or key == "AbortOnFail"
            else:
                action[key] = value
    return (
        abort_on_fail
        and action.get("When") == "PreTransaction"
        and _invokes_snap_pac_pre(action.get("Exec", ""))
        and any(_covers_every_upgrade(trigger) for trigger in triggers)
    )


def pacman_hook_takes_snapshot() -> bool:
    """True only for an active, unmasked snap-pac hook that runs before the transaction."""
    for name, path in effective_hooks().items():
        if "snap-pac" in name and _is_snap_pac_pre_hook(_hook_text(path)):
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
    if not (SNAPPER_CONFIG_DIR / SNAPPER_CONFIG).is_file():
        return {
            "strategy": "unavailable",
            "ok": False,
            "detail": f"Snapper has no '{SNAPPER_CONFIG}' config, so a snapshot would capture nothing.",
        }
    if pacman_hook_takes_snapshot():
        return {
            "strategy": "pacman-hook",
            "ok": True,
            "detail": "An active snap-pac pacman hook takes the pre-update snapshot.",
        }
    detail = "This app takes a snapshot before the update and stops if it fails."
    if omarchy_tries_snapshot():
        detail = (
            "Omarchy also tries a snapshot, but continues if it fails, "
            "so this app takes its own before the update and stops if that fails."
        )
    return {"strategy": "osu-managed", "ok": True, "detail": detail}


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
