"""Terminal status view opened from the desktop launcher."""

from __future__ import annotations

import os
import sys
from typing import Any, Callable

from osu import flow
from osu.config import load
from osu.paths import config_file
from osu.state import load_state, public_status

InputFn = Callable[[str], str]


def show_status() -> None:
    state = load_state()
    status = public_status(state)
    print(f"{status['label']} [{status['color']}]")
    if status.get("detail"):
        print(status["detail"])
    if status.get("waiting_for"):
        print("Waiting for: " + "; ".join(status["waiting_for"]))


def show_settings() -> None:
    cfg = load()
    print(f"mode = {cfg['mode']}")
    print(f"schedule.on_calendar = {cfg['schedule']['on_calendar']}")
    access = cfg["accessibility"]
    for key in (
        "color_palette",
        "status_text_labels",
        "high_contrast",
        "distinct_shapes",
        "large_text",
        "plain_notifications",
        "reduced_motion",
    ):
        value = access[key]
        if isinstance(value, bool):
            value = str(value).lower()
        print(f"accessibility.{key} = {value}")
    print(f"Edit settings in {config_file()}")


def installed_command() -> str:
    from osu.paths import user_bin

    candidate = user_bin() / "omarchy-safe-update"
    if candidate.exists():
        return str(candidate)
    invoked = sys.argv[0]
    if invoked and invoked != "-m":
        return invoked
    return "omarchy-safe-update"


def relaunch_in_terminal() -> int:
    from osu.runner import which

    command = [installed_command(), "menu"]
    launcher = None
    if which("omarchy-launch-terminal"):
        launcher = ["omarchy-launch-terminal", *command]
    elif which("xdg-terminal-exec"):
        launcher = ["xdg-terminal-exec", *command]
    if not launcher:
        print("Open a terminal and run: omarchy-safe-update menu")
        return 1
    os.execvp(launcher[0], launcher)
    return 1


def run_menu(*, from_desktop: bool = False, input_fn: InputFn = input) -> int:
    if from_desktop and not sys.stdin.isatty():
        return relaunch_in_terminal()
    while True:
        print("Omarchy Safe Update")
        show_status()
        print()
        print("1) Check now")
        print("2) Update now")
        print("3) Settings")
        print("4) Quit")
        try:
            choice = input_fn("Choose 1, 2, 3, or 4: ").strip()
        except EOFError:
            print()
            return 0
        if choice in {"4", "q", "quit"}:
            return 0
        if choice == "1":
            state = flow.check_now(load())
            print(state.get("label"))
            print(state.get("detail"))
        elif choice == "2":
            flow.approve(load())
        elif choice == "3":
            show_settings()
        else:
            print("Choose 1, 2, 3, or 4.")
        print()
