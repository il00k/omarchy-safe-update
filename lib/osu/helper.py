"""Optional download helper. Background use is sudo -n only; never prompt."""

from __future__ import annotations

import os
import stat
from pathlib import Path
from typing import Callable

from osu.runner import Result, run, run_passthrough

Runner = Callable[..., Result]

HELPER_PATH = Path("/usr/local/libexec/omarchy-safe-update-download")
SUDOERS_PATH = Path("/etc/sudoers.d/omarchy-safe-update-download")


SUDO = "/usr/bin/sudo"


def trusted_helper() -> Path | None:
    """The fixed helper path, only when it is a root-owned, non-writable regular file."""
    path = HELPER_PATH
    try:
        info = path.lstat()
    except OSError:
        return None
    if not stat.S_ISREG(info.st_mode):
        return None
    if (info.st_mode & 0o022) != 0 or (info.st_mode & 0o111) == 0:
        return None
    if info.st_uid != 0:
        return None
    return path


def download_with_helper(*, dry_run: bool = False, runner: Runner = run) -> tuple[bool, str]:
    if trusted_helper() is None:
        return False, "the optional download helper is not installed"
    # Only the constant path ever reaches sudo, never a path from the environment.
    argv = [SUDO, "-n", str(HELPER_PATH)]
    if dry_run:
        return True, f"dry-run: would run {' '.join(argv)}"
    # Background and timer runs must never prompt for a password.
    if runner is run:
        from osu.progress import feed_line
        from osu.runner import run_streaming

        result = run_streaming(argv, feed_line, timeout=1800)
    else:
        result = runner(argv, timeout=1800)
        from osu.progress import feed_line

        for line in (result.stdout or "").splitlines():
            feed_line(line)
    if result.ok:
        return True, "downloaded packages with the private scratch database"
    detail = result.stderr.strip() or result.stdout.strip() or "sudo -n failed"
    return False, f"sudo -n download helper failed without prompting: {detail}"


def print_sudoers(user: str | None = None) -> str:
    name = user or os.environ.get("USER") or "YOUR_USER"
    return (
        "# Optional: passwordless access to the argument-less download helper only.\n"
        "# This does NOT grant rights to omarchy update, pacman, or yay.\n"
        f"{name} ALL=(root) NOPASSWD: {HELPER_PATH}\n"
    )


def install_helper(source: Path, *, assume_yes: bool = False) -> int:
    if os.geteuid() == 0:
        print("Install the helper from your normal user account; the installer will ask sudo once.")
        return 1
    if not source.is_file():
        print(f"Helper source is missing: {source}")
        return 1
    print("This optional helper lets background downloads fetch packages.")
    print("It accepts no arguments, uses a private scratch database, and never installs packages.")
    print("It does not grant passwordless rights to omarchy update.")
    if not assume_yes:
        answer = input("Type yes to install the helper with sudo: ").strip().lower()
        if answer not in {"y", "yes"}:
            print("Helper was not installed.")
            return 1
    dest_dir = str(HELPER_PATH.parent)
    code = run_passthrough([SUDO, "install", "-d", "-o", "root", "-g", "root", "-m", "0755", dest_dir])
    if code != 0:
        return code
    return run_passthrough(
        [SUDO, "install", "-o", "root", "-g", "root", "-m", "0755", str(source), str(HELPER_PATH)]
    )


def uninstall_helper() -> tuple[bool, str]:
    leftover = []
    if HELPER_PATH.exists() or HELPER_PATH.is_symlink():
        result = run([SUDO, "-n", "rm", "-f", str(HELPER_PATH)], timeout=15)
        if result.ok and not HELPER_PATH.exists():
            pass
        else:
            leftover.append(f"remove the helper with: sudo rm -f {HELPER_PATH}")
    if SUDOERS_PATH.exists():
        leftover.append(f"remove the sudoers file with: sudo rm -f {SUDOERS_PATH}")
    if leftover:
        return False, "; ".join(leftover)
    return True, "download helper is not present"
