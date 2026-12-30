"""Open a terminal or the status window and leave it running."""

from __future__ import annotations

import os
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


def terminal_argv(command: list[str]) -> list[str] | None:
    """Return a launcher that keeps the command in the terminal foreground."""
    if which("omarchy-launch-floating-terminal-with-presentation"):
        return ["omarchy-launch-floating-terminal-with-presentation", *command]
    if which("omarchy-launch-terminal"):
        return ["omarchy-launch-terminal", *command]
    if which("xdg-terminal-exec"):
        return ["xdg-terminal-exec", "--", *command]
    return None


def open_terminal(command: list[str]) -> int:
    launcher = terminal_argv(command)
    if not launcher:
        print("Open a terminal and run: " + " ".join(command))
        return 1
    os.execvp(launcher[0], launcher)
    return 1


def open_window() -> int:
    """Open the status window. The process stays up until Close."""
    try:
        import tkinter  # noqa: F401
    except ImportError:
        return open_terminal([installed_command(), "menu"])
    from osu.gui import run_window

    return run_window()
