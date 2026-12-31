"""Terminal status view opened from the desktop launcher."""

from __future__ import annotations

import os
import sys
from typing import Any, Callable

from osu import flow
from osu.config import load
from osu.news import safe_text
from osu.paths import config_file
from osu.state import load_state, public_status

InputFn = Callable[[str], str]


def show_status() -> None:
    state = load_state()
    status = public_status(state)
    print(f"{safe_text(status['label'])} [{safe_text(status['color'])}]")
    if status.get("detail"):
        print(safe_text(status["detail"]))
    if status.get("waiting_for"):
        print("Waiting for: " + "; ".join(safe_text(item) for item in status["waiting_for"]))
    categories = status.get("categories") or {}
    packages = list(status.get("packages") or [])
    if packages:
        print("System updates:")
        for line in packages:
            print(f"  {safe_text(line)}")
    plugins = list(categories.get("plugins") or [])
    if plugins:
        print("Plugin updates:")
        for name in plugins:
            print(f"  {safe_text(name)}")


def show_settings(input_fn: InputFn = input) -> None:
    from osu.config import ConfigError, save_values

    while True:
        cfg = load()
        print(f"mode = {cfg['mode']}")
        print(f"schedule.on_calendar = {cfg['schedule']['on_calendar']}")
        access = cfg["accessibility"]
        print(f"accessibility.color_palette = {access['color_palette']}")
        print(f"accessibility.high_contrast = {str(access['high_contrast']).lower()}")
        print(f"accessibility.reduced_motion = {str(access['reduced_motion']).lower()}")
        print("1) Notify only")
        print("2) Approve")
        print("3) Download")
        print("4) Change schedule")
        print("5) Toggle colorblind-safe accents")
        print("6) Back")
        try:
            choice = input_fn("Choose 1 to 6: ").strip()
        except EOFError:
            print()
            return
        try:
            if choice == "1":
                save_values({"mode": "notify"})
            elif choice == "2":
                save_values({"mode": "approve"})
            elif choice == "3":
                save_values({"mode": "download"})
            elif choice == "4":
                value = input_fn("Schedule, for example *-*-* 09:00:00: ").strip()
                save_values({"schedule.on_calendar": value})
            elif choice == "5":
                nxt = "theme" if access["color_palette"] == "colorblind-safe" else "colorblind-safe"
                save_values({"accessibility.color_palette": nxt})
            elif choice in {"6", "q", "back"}:
                return
            else:
                print("Choose 1 to 6.")
        except (ConfigError, ValueError) as exc:
            print(f"Settings were not saved: {exc}")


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
        launcher = ["xdg-terminal-exec", "--", *command]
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
            print(safe_text(state.get("label")))
            print(safe_text(state.get("detail")))
        elif choice == "2":
            flow.approve(load())
        elif choice == "3":
            show_settings(input_fn)
        else:
            print("Choose 1, 2, 3, or 4.")
        print()
