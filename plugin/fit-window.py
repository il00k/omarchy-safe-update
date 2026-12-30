#!/usr/bin/env python3
"""Resize the Safe Update window and keep its top edge in place."""

from __future__ import annotations

import json
import os
import subprocess
import sys

TITLE = "Omarchy Safe Update"


def dispatch(lua: str, legacy: list[str]) -> bool:
    result = subprocess.run(["hyprctl", "dispatch", lua], capture_output=True, text=True)
    if result.returncode == 0 and result.stdout.strip() == "ok":
        return True
    fallback = subprocess.run(["hyprctl", "dispatch", *legacy], capture_output=True, text=True)
    if fallback.returncode == 0 and fallback.stdout.strip() in {"ok", ""}:
        return True
    sys.stderr.write(
        "Could not resize the Safe Update window. Lua dispatch: %s %s Legacy dispatch: %s %s\n"
        % (result.stdout.strip(), result.stderr.strip(), fallback.stdout.strip(), fallback.stderr.strip())
    )
    return False


def clients() -> list[dict]:
    return json.loads(subprocess.check_output(["hyprctl", "clients", "-j"]))


def find_window(items: list[dict]) -> dict | None:
    return next((item for item in items if item.get("title") == TITLE), None)


def pixel(value: object) -> int:
    return int(round(float(value)))


def place(keep_x: int, keep_y: int, width: int, height: int, monitor: dict) -> tuple[int, int]:
    scale = float(monitor.get("scale") or 1)
    rotated = int(monitor.get("transform") or 0) % 2 == 1
    logical_w = pixel((monitor["height"] if rotated else monitor["width"]) / scale)
    logical_h = pixel((monitor["width"] if rotated else monitor["height"]) / scale)
    reserved = monitor.get("reserved") or [0, 0, 0, 0]
    work_left = pixel(monitor["x"]) + pixel(reserved[0])
    work_top = pixel(monitor["y"]) + pixel(reserved[1])
    work_right = pixel(monitor["x"]) + logical_w - pixel(reserved[2])
    work_bottom = pixel(monitor["y"]) + logical_h - pixel(reserved[3])
    next_x = keep_x
    next_y = keep_y
    if next_y + height > work_bottom:
        next_y = work_bottom - height
    if next_y < work_top:
        next_y = work_top
    if next_x + width > work_right:
        next_x = work_right - width
    if next_x < work_left:
        next_x = work_left
    return next_x, next_y


def anchor_path() -> str:
    state = os.environ.get("XDG_STATE_HOME") or os.path.join(os.path.expanduser("~"), ".local", "state")
    return os.path.join(state, "omarchy-safe-update", "help-anchor.json")


def save_anchor(x: int, y: int, session: int | None = None) -> None:
    path = anchor_path()
    os.makedirs(os.path.dirname(path), exist_ok=True)
    payload = {"x": x, "y": y}
    if session is not None:
        payload["session"] = session
    with open(path, "w", encoding="utf-8") as handle:
        json.dump(payload, handle)


def load_anchor(session: int | None = None) -> tuple[int, int] | None:
    path = anchor_path()
    try:
        with open(path, encoding="utf-8") as handle:
            data = json.load(handle)
        if session is not None and data.get("session") != session:
            return None
        return pixel(data["x"]), pixel(data["y"])
    except (OSError, KeyError, TypeError, ValueError, json.JSONDecodeError):
        return None


def clear_anchor() -> None:
    try:
        os.remove(anchor_path())
    except OSError:
        pass


def session_path() -> str:
    return os.path.join(os.path.dirname(anchor_path()), "fit-session")


def write_session(value: int) -> None:
    path = session_path()
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as handle:
        handle.write(str(value))


def session_matches(expected: int | None) -> bool:
    if expected is None:
        return True
    try:
        with open(session_path(), encoding="utf-8") as handle:
            return int(handle.read().strip()) == expected
    except (OSError, ValueError):
        return False


def main(argv: list[str]) -> int:
    if len(argv) == 2 and argv[1] == "clear":
        clear_anchor()
        return 0
    if len(argv) == 3 and argv[1] == "session":
        write_session(pixel(argv[2]))
        return 0
    if len(argv) not in {3, 4, 5}:
        sys.stderr.write("Usage: fit-window.py WIDTH HEIGHT [help|help-start|restore] [SESSION]\n")
        return 2
    width = pixel(argv[1])
    height = pixel(argv[2])
    mode = argv[3] if len(argv) >= 4 else "grow"
    session = pixel(argv[4]) if len(argv) == 5 else None
    if not session_matches(session):
        return 3
    window_info = find_window(clients())
    if not window_info:
        sys.stderr.write("Could not find the Safe Update window to resize it.\n")
        return 1
    address = window_info.get("address") or ""
    window = "address:" + address
    keep_x = pixel(window_info["at"][0])
    keep_y = pixel(window_info["at"][1])
    if mode == "help-start":
        clear_anchor()
        save_anchor(keep_x, keep_y, session)
        mode = "help"
    elif mode == "help":
        saved = load_anchor(session)
        if saved is None:
            save_anchor(keep_x, keep_y, session)
        else:
            keep_x, keep_y = saved
    elif mode == "restore":
        saved = load_anchor(session)
        if saved is not None:
            keep_x, keep_y = saved
    monitors = json.loads(subprocess.check_output(["hyprctl", "monitors", "-j"]))
    monitor = next((item for item in monitors if item.get("id") == window_info.get("monitor")), None)
    if mode == "help" and monitor:
        scale = float(monitor.get("scale") or 1)
        rotated = int(monitor.get("transform") or 0) % 2 == 1
        logical_h = pixel((monitor["width"] if rotated else monitor["height"]) / scale)
        reserved = monitor.get("reserved") or [0, 0, 0, 0]
        work_bottom = pixel(monitor["y"]) + logical_h - pixel(reserved[3])
        height = min(height, max(1, work_bottom - keep_y))
    if not session_matches(session):
        return 3
    resized = dispatch(
        'hl.dsp.window.resize({ window = "%s", x = %d, y = %d })' % (window, width, height),
        ["resizewindowpixel", "exact %d %d,address:%s" % (width, height, address)],
    )
    if not resized:
        return 1
    window_info = find_window(clients())
    if not window_info:
        return 0
    monitors = json.loads(subprocess.check_output(["hyprctl", "monitors", "-j"]))
    monitor = next((item for item in monitors if item.get("id") == window_info.get("monitor")), None)
    if not monitor:
        return 0
    current_x = pixel(window_info["at"][0])
    current_y = pixel(window_info["at"][1])
    current_w = pixel(window_info["size"][0])
    current_h = pixel(window_info["size"][1])
    if mode == "help":
        next_x, next_y = keep_x, keep_y
    else:
        next_x, next_y = place(keep_x, keep_y, current_w, current_h, monitor)
    if (next_x, next_y) != (current_x, current_y):
        if not session_matches(session):
            return 3
        moved = dispatch(
            'hl.dsp.window.move({ window = "%s", x = %d, y = %d })' % (window, next_x, next_y),
            ["movewindowpixel", "exact %d %d,address:%s" % (next_x, next_y, address)],
        )
        if not moved:
            return 1
    if mode == "restore":
        clear_anchor()
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
