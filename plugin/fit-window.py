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


def work_area(monitor: dict) -> tuple[int, int, int, int]:
    scale = float(monitor.get("scale") or 1)
    rotated = int(monitor.get("transform") or 0) % 2 == 1
    logical_w = pixel((monitor["height"] if rotated else monitor["width"]) / scale)
    logical_h = pixel((monitor["width"] if rotated else monitor["height"]) / scale)
    reserved = monitor.get("reserved") or [0, 0, 0, 0]
    work_left = pixel(monitor["x"]) + pixel(reserved[0])
    work_top = pixel(monitor["y"]) + pixel(reserved[1])
    work_right = pixel(monitor["x"]) + logical_w - pixel(reserved[2])
    work_bottom = pixel(monitor["y"]) + logical_h - pixel(reserved[3])
    return work_left, work_top, work_right, work_bottom


def place(keep_x: int, keep_y: int, width: int, height: int, monitor: dict) -> tuple[int, int]:
    work_left, work_top, work_right, work_bottom = work_area(monitor)
    next_x = keep_x
    next_y = keep_y
    if next_y < work_top:
        next_y = work_top
    if next_y >= work_bottom or next_y + height > work_bottom:
        next_y = max(work_top, work_bottom - height)
    if next_x + width > work_right:
        next_x = work_right - width
    if next_x < work_left:
        next_x = work_left
    return next_x, next_y


def cap_height(keep_y: int, height: int, monitor: dict) -> int:
    _work_left, work_top, _work_right, work_bottom = work_area(monitor)
    work_h = max(1, work_bottom - work_top)
    height = min(height, work_h)
    top = keep_y if keep_y >= work_top else work_top
    if top >= work_bottom:
        return height
    return min(height, max(1, work_bottom - top))


def can_keep_top(keep_y: int, height: int, current_h: int, monitor: dict) -> bool:
    _work_left, work_top, _work_right, work_bottom = work_area(monitor)
    if keep_y < work_top or keep_y >= work_bottom:
        return False
    remaining = work_bottom - keep_y
    return remaining >= min(height, current_h)


def anchor_path() -> str:
    state = os.environ.get("XDG_STATE_HOME") or os.path.join(os.path.expanduser("~"), ".local", "state")
    return os.path.join(state, "omarchy-safe-update", "help-anchor.json")


def clear_anchor() -> None:
    try:
        os.remove(anchor_path())
    except OSError:
        pass


def origin_path() -> str:
    return os.path.join(os.path.dirname(anchor_path()), "fit-origin.json")


def save_origin(x: int, y: int, session: int | None, width: int, height: int) -> None:
    path = origin_path()
    os.makedirs(os.path.dirname(path), exist_ok=True)
    payload = {"x": x, "y": y, "width": width, "height": height}
    if session is not None:
        payload["session"] = session
    with open(path, "w", encoding="utf-8") as handle:
        json.dump(payload, handle)


def load_origin(session: int | None) -> tuple[int, int] | None:
    try:
        with open(origin_path(), encoding="utf-8") as handle:
            data = json.load(handle)
        if session is not None and data.get("session") != session:
            return None
        return pixel(data["x"]), pixel(data["y"])
    except (OSError, KeyError, TypeError, ValueError, json.JSONDecodeError):
        return None


def clear_origin(session: int | None = None) -> None:
    if session is not None:
        if not session_matches(session):
            return
        try:
            with open(origin_path(), encoding="utf-8") as handle:
                data = json.load(handle)
            saved = data.get("session")
            if saved is not None and pixel(saved) != session:
                return
        except (OSError, TypeError, ValueError, json.JSONDecodeError):
            return
    try:
        os.remove(origin_path())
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
        clear_origin()
        return 0
    if len(argv) == 3 and argv[1] == "session":
        write_session(pixel(argv[2]))
        clear_origin()
        return 0
    if len(argv) not in {3, 4, 5}:
        sys.stderr.write("Usage: fit-window.py WIDTH HEIGHT [help|help-start|restore] [SESSION]\n")
        return 2
    width = pixel(argv[1])
    height = pixel(argv[2])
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
    current_h = pixel(window_info["size"][1])
    saved = load_origin(session)
    if saved is None:
        save_origin(keep_x, keep_y, session, width, height)
    else:
        keep_x, keep_y = saved
    monitors = json.loads(subprocess.check_output(["hyprctl", "monitors", "-j"]))
    monitor = next((item for item in monitors if item.get("id") == window_info.get("monitor")), None)
    if monitor:
        if can_keep_top(keep_y, height, current_h, monitor):
            height = cap_height(keep_y, height, monitor)
        else:
            _work_left, work_top, _work_right, work_bottom = work_area(monitor)
            height = min(height, max(1, work_bottom - work_top))
        keep_x, keep_y = place(keep_x, keep_y, width, height, monitor)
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
        clear_origin(session)
        return 0
    monitors = json.loads(subprocess.check_output(["hyprctl", "monitors", "-j"]))
    monitor = next((item for item in monitors if item.get("id") == window_info.get("monitor")), None)
    if not monitor:
        clear_origin(session)
        return 0
    current_x = pixel(window_info["at"][0])
    current_y = pixel(window_info["at"][1])
    current_w = pixel(window_info["size"][0])
    current_h = pixel(window_info["size"][1])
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
    clear_origin(session)
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
