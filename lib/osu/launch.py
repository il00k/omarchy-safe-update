"""Open a terminal or the status window and leave it running."""

from __future__ import annotations

import os
import subprocess
import sys

from osu.runner import which


def installed_command() -> str:
    from osu.paths import user_bin

    candidate = user_bin() / "omarchy-safe-update"
    if candidate.exists():
        return str(candidate)
    invoked = sys.argv[0]
    if invoked and invoked != "-m":
        return invoked
    return "omarchy-safe-update"


def terminal_argv(command: list[str], *, presentation: bool = True) -> list[str] | None:
    """Return a launcher that keeps the command in the terminal foreground."""
    if presentation and which("omarchy-launch-floating-terminal-with-presentation"):
        return ["omarchy-launch-floating-terminal-with-presentation", *command]
    if which("omarchy-launch-terminal"):
        return ["omarchy-launch-terminal", *command]
    if which("xdg-terminal-exec"):
        return ["xdg-terminal-exec", "--", *command]
    return None


def open_terminal(command: list[str], *, presentation: bool = True) -> int:
    launcher = terminal_argv(command, presentation=presentation)
    if not launcher:
        print("Open a terminal and run: " + " ".join(command))
        return 1
    os.execvp(launcher[0], launcher)
    return 1


def open_bar_popup() -> bool:
    """Ask the Omarchy bar to open the Safe Update popup. No extra package."""
    if not which("omarchy-shell"):
        return False
    completed = subprocess.run(
        ["omarchy-shell", "io.github.il00k.safe-update", "open"],
        check=False,
        capture_output=True,
        text=True,
    )
    if completed.returncode != 0:
        return False
    # qs ipc can print a missing-target error and still exit zero.
    return (completed.stdout or "").strip() == "ok"


def open_window() -> int:
    """Open the bar popup when the shell answers. Otherwise use the terminal menu."""
    if open_bar_popup():
        return 0
    return open_terminal([installed_command(), "menu"], presentation=False)
