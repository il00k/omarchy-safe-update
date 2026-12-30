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


def _window_pid_path():
    from osu.paths import state_dir

    return state_dir() / "window.pid"


def _existing_window_pid() -> int | None:
    path = _window_pid_path()
    if not path.is_file():
        return None
    try:
        pid = int(path.read_text(encoding="utf-8").strip())
    except (OSError, ValueError):
        return None
    try:
        os.kill(pid, 0)
    except OSError:
        return None
    return pid


def _focus_window() -> None:
    if which("hyprctl"):
        subprocess.run(["hyprctl", "dispatch", "focuswindow", "title:Safe Update"], check=False, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    elif which("wmctrl"):
        subprocess.run(["wmctrl", "-a", "Safe Update"], check=False, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def open_window() -> int:
    """Open the status window. A second click focuses the window already open."""
    existing = _existing_window_pid()
    if existing:
        _focus_window()
        return 0
    try:
        import tkinter  # noqa: F401
    except ImportError:
        return open_terminal([installed_command(), "menu"])
    from osu.gui import run_window
    from osu.paths import ensure_private_dir, state_dir

    ensure_private_dir(state_dir())
    path = _window_pid_path()
    path.write_text(f"{os.getpid()}\n", encoding="utf-8")
    try:
        return run_window()
    finally:
        try:
            if path.read_text(encoding="utf-8").strip() == str(os.getpid()):
                path.unlink(missing_ok=True)
        except OSError:
            pass
