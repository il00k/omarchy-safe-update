#!/usr/bin/env python3
"""Resize the Safe Update window and keep its top edge in place."""

from __future__ import annotations

import json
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


def main(argv: list[str]) -> int:
    if len(argv) != 3:
        sys.stderr.write("Usage: fit-window.py WIDTH HEIGHT\n")
        return 2
    width = pixel(argv[1])
    height = pixel(argv[2])
    window_info = find_window(clients())
    if not window_info:
        sys.stderr.write("Could not find the Safe Update window to resize it.\n")
        return 1
    address = window_info.get("address") or ""
    window = "address:" + address
    keep_x = pixel(window_info["at"][0])
    keep_y = pixel(window_info["at"][1])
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
    next_x, next_y = place(keep_x, keep_y, current_w, current_h, monitor)
    if (next_x, next_y) != (current_x, current_y):
        moved = dispatch(
            'hl.dsp.window.move({ window = "%s", x = %d, y = %d })' % (window, next_x, next_y),
            ["movewindowpixel", "exact %d %d,address:%s" % (next_x, next_y, address)],
        )
        if not moved:
            return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
