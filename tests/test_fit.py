from __future__ import annotations

import json
import os
import stat
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
FIT = ROOT / "plugin" / "fit-window.py"

FAKE_HYPRCTL = r'''#!/usr/bin/env python3
import json
import os
import sys
from pathlib import Path

state_path = Path(os.environ["OSU_FIT_STATE"])
state = json.loads(state_path.read_text())
args = sys.argv[1:]

def save():
    state_path.write_text(json.dumps(state))

if args[:2] == ["clients", "-j"]:
    print(json.dumps([state["window"]]))
    raise SystemExit(0)
if args[:2] == ["monitors", "-j"]:
    print(json.dumps([state["monitor"]]))
    raise SystemExit(0)
if args[:1] == ["dispatch"]:
    command = " ".join(args[1:])
    state.setdefault("dispatches", []).append(command)
    window = state["window"]
    if "window.resize" in command or command.startswith("resizewindowpixel"):
        old_h = window["size"][1]
        new_h = state["resize_to"][1]
        if "y = " in command:
            new_h = int(command.split("y = ", 1)[1].split("}", 1)[0])
        window["size"] = [state["resize_to"][0], new_h]
        # Hyprland grows from the center.
        window["at"][1] = int(window["at"][1] - (new_h - old_h) / 2)
        save()
        print("ok")
        raise SystemExit(0)
    if "window.move" in command or command.startswith("movewindowpixel"):
        if state.get("fail_move"):
            print("move failed", file=sys.stderr)
            raise SystemExit(1)
        if "x = " in command:
            x = int(command.split("x = ", 1)[1].split(",", 1)[0])
            y = int(command.split("y = ", 1)[1].split("}", 1)[0])
        else:
            parts = command.split("exact ", 1)[1].split(",", 1)[0].split()
            x, y = int(parts[0]), int(parts[1])
        window["at"] = [x, y]
        save()
        print("ok")
        raise SystemExit(0)
    print("unknown dispatch", file=sys.stderr)
    raise SystemExit(1)
print("unknown command", file=sys.stderr)
raise SystemExit(1)
'''


class FitWindowTests(unittest.TestCase):
    def run_fit(self, window_at, window_size, resize_to, reserved=None, monitor=None, mode=None):
        with tempfile.TemporaryDirectory() as tmp:
            bindir = Path(tmp) / "bin"
            bindir.mkdir()
            hyprctl = bindir / "hyprctl"
            hyprctl.write_text(FAKE_HYPRCTL, encoding="utf-8")
            hyprctl.chmod(hyprctl.stat().st_mode | stat.S_IEXEC)
            state_path = Path(tmp) / "state.json"
            state_path.write_text(
                json.dumps(
                    {
                        "window": {
                            "title": "Omarchy Safe Update",
                            "address": "0xabc",
                            "monitor": 0,
                            "at": list(window_at),
                            "size": list(window_size),
                        },
                        "monitor": monitor
                        or {
                            "id": 0,
                            "x": 0,
                            "y": 0,
                            "width": 1920,
                            "height": 1080,
                            "scale": 1,
                            "transform": 0,
                            "reserved": reserved or [0, 20, 0, 0],
                        },
                        "resize_to": list(resize_to),
                        "dispatches": [],
                    }
                ),
                encoding="utf-8",
            )
            env = os.environ.copy()
            env["PATH"] = str(bindir) + os.pathsep + env.get("PATH", "")
            env["OSU_FIT_STATE"] = str(state_path)
            env["XDG_STATE_HOME"] = str(Path(tmp) / "state")
            command = [sys.executable, str(FIT), str(resize_to[0]), str(resize_to[1])]
            if mode:
                command.append(mode)
            result = subprocess.run(
                command,
                check=False,
                capture_output=True,
                text=True,
                env=env,
            )
            state = json.loads(state_path.read_text(encoding="utf-8"))
            return result, state

    def test_settings_grow_keeps_the_dragged_top_edge(self) -> None:
        result, state = self.run_fit((243, 65), (580, 538), (580, 653))
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(state["window"]["at"], [243, 65])
        self.assertEqual(state["window"]["size"], [580, 653])

    def test_grow_caps_height_and_keeps_the_top_edge_when_the_bottom_would_leave_the_screen(self) -> None:
        result, state = self.run_fit((243, 500), (580, 538), (580, 653))
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(state["window"]["at"], [243, 500])
        self.assertEqual(state["window"]["size"][1], 1080 - 500)
        self.assertGreaterEqual(state["window"]["at"][1], 20)

    def test_grow_never_moves_above_the_reserved_bar(self) -> None:
        result, state = self.run_fit((40, 200), (580, 538), (580, 1070))
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(state["window"]["at"][1], 200)
        self.assertEqual(state["window"]["size"][1], 1080 - 200)
        self.assertGreaterEqual(state["window"]["at"][1], 20)

    def test_help_keeps_the_top_edge_and_caps_height(self) -> None:
        result, state = self.run_fit(
            (200, 160),
            (920, 500),
            (920, 653),
            monitor={
                "id": 0,
                "x": 0,
                "y": 0,
                "width": 1366,
                "height": 768,
                "scale": 1,
                "transform": 0,
                "reserved": [0, 20, 0, 0],
            },
            mode="help-start",
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(state["window"]["at"], [200, 160])
        self.assertEqual(state["window"]["size"][1], 768 - 160)

    def test_help_back_restores_the_original_top_edge(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            bindir = Path(tmp) / "bin"
            bindir.mkdir()
            hyprctl = bindir / "hyprctl"
            hyprctl.write_text(FAKE_HYPRCTL, encoding="utf-8")
            hyprctl.chmod(hyprctl.stat().st_mode | stat.S_IEXEC)
            state_path = Path(tmp) / "state.json"
            monitor = {
                "id": 0,
                "x": 0,
                "y": 0,
                "width": 1366,
                "height": 768,
                "scale": 1,
                "transform": 0,
                "reserved": [0, 20, 0, 0],
            }
            state_path.write_text(
                json.dumps(
                    {
                        "window": {
                            "title": "Omarchy Safe Update",
                            "address": "0xabc",
                            "monitor": 0,
                            "at": [200, 160],
                            "size": [920, 500],
                        },
                        "monitor": monitor,
                        "resize_to": [920, 653],
                        "dispatches": [],
                    }
                ),
                encoding="utf-8",
            )
            env = os.environ.copy()
            env["PATH"] = str(bindir) + os.pathsep + env.get("PATH", "")
            env["OSU_FIT_STATE"] = str(state_path)
            env["XDG_STATE_HOME"] = str(Path(tmp) / "state")
            opened = subprocess.run(
                [sys.executable, str(FIT), "920", "653", "help-start"],
                check=False,
                capture_output=True,
                text=True,
                env=env,
            )
            self.assertEqual(opened.returncode, 0, opened.stderr)
            state = json.loads(state_path.read_text(encoding="utf-8"))
            self.assertEqual(state["window"]["at"], [200, 160])
            state["resize_to"] = [920, 500]
            state_path.write_text(json.dumps(state), encoding="utf-8")
            restored = subprocess.run(
                [sys.executable, str(FIT), "920", "500", "restore"],
                check=False,
                capture_output=True,
                text=True,
                env=env,
            )
            self.assertEqual(restored.returncode, 0, restored.stderr)
            state = json.loads(state_path.read_text(encoding="utf-8"))
            self.assertEqual(state["window"]["at"], [200, 160])
            self.assertEqual(state["window"]["size"][1], 500)

    def test_failed_help_restore_keeps_the_saved_anchor(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            bindir = Path(tmp) / "bin"
            bindir.mkdir()
            hyprctl = bindir / "hyprctl"
            hyprctl.write_text(FAKE_HYPRCTL, encoding="utf-8")
            hyprctl.chmod(hyprctl.stat().st_mode | stat.S_IEXEC)
            state_path = Path(tmp) / "state.json"
            state_home = Path(tmp) / "state"
            state_path.write_text(
                json.dumps(
                    {
                        "window": {
                            "title": "Omarchy Safe Update",
                            "address": "0xabc",
                            "monitor": 0,
                            "at": [200, 160],
                            "size": [920, 500],
                        },
                        "monitor": {
                            "id": 0,
                            "x": 0,
                            "y": 0,
                            "width": 1366,
                            "height": 768,
                            "scale": 1,
                            "transform": 0,
                            "reserved": [0, 20, 0, 0],
                        },
                        "resize_to": [920, 653],
                        "dispatches": [],
                    }
                ),
                encoding="utf-8",
            )
            env = os.environ.copy()
            env["PATH"] = str(bindir) + os.pathsep + env.get("PATH", "")
            env["OSU_FIT_STATE"] = str(state_path)
            env["XDG_STATE_HOME"] = str(state_home)
            opened = subprocess.run(
                [sys.executable, str(FIT), "920", "653", "help-start"],
                check=False,
                capture_output=True,
                text=True,
                env=env,
            )
            self.assertEqual(opened.returncode, 0, opened.stderr)
            state = json.loads(state_path.read_text(encoding="utf-8"))
            self.assertEqual(state["window"]["at"], [200, 160])
            state["resize_to"] = [920, 500]
            state["fail_move"] = True
            state_path.write_text(json.dumps(state), encoding="utf-8")
            failed = subprocess.run(
                [sys.executable, str(FIT), "920", "500", "restore"],
                check=False,
                capture_output=True,
                text=True,
                env=env,
            )
            self.assertNotEqual(failed.returncode, 0)
            state = json.loads(state_path.read_text(encoding="utf-8"))
            state["fail_move"] = False
            state_path.write_text(json.dumps(state), encoding="utf-8")
            restored = subprocess.run(
                [sys.executable, str(FIT), "920", "500", "restore"],
                check=False,
                capture_output=True,
                text=True,
                env=env,
            )
            self.assertEqual(restored.returncode, 0, restored.stderr)
            state = json.loads(state_path.read_text(encoding="utf-8"))
            self.assertEqual(state["window"]["at"][1], 160)
            self.assertEqual(state["window"]["size"][1], 500)

    def test_help_retry_keeps_the_first_saved_anchor(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            bindir = Path(tmp) / "bin"
            bindir.mkdir()
            hyprctl = bindir / "hyprctl"
            hyprctl.write_text(FAKE_HYPRCTL, encoding="utf-8")
            hyprctl.chmod(hyprctl.stat().st_mode | stat.S_IEXEC)
            state_path = Path(tmp) / "state.json"
            state_home = Path(tmp) / "state"
            state_path.write_text(
                json.dumps(
                    {
                        "window": {
                            "title": "Omarchy Safe Update",
                            "address": "0xabc",
                            "monitor": 0,
                            "at": [200, 160],
                            "size": [920, 500],
                        },
                        "monitor": {
                            "id": 0,
                            "x": 0,
                            "y": 0,
                            "width": 1366,
                            "height": 768,
                            "scale": 1,
                            "transform": 0,
                            "reserved": [0, 20, 0, 0],
                        },
                        "resize_to": [920, 653],
                        "dispatches": [],
                    }
                ),
                encoding="utf-8",
            )
            env = os.environ.copy()
            env["PATH"] = str(bindir) + os.pathsep + env.get("PATH", "")
            env["OSU_FIT_STATE"] = str(state_path)
            env["XDG_STATE_HOME"] = str(state_home)
            started = subprocess.run(
                [sys.executable, str(FIT), "920", "653", "help-start"],
                check=False,
                capture_output=True,
                text=True,
                env=env,
            )
            self.assertEqual(started.returncode, 0, started.stderr)
            state = json.loads(state_path.read_text(encoding="utf-8"))
            self.assertEqual(state["window"]["at"], [200, 160])
            retried = subprocess.run(
                [sys.executable, str(FIT), "920", "653", "help"],
                check=False,
                capture_output=True,
                text=True,
                env=env,
            )
            self.assertEqual(retried.returncode, 0, retried.stderr)
            state = json.loads(state_path.read_text(encoding="utf-8"))
            self.assertEqual(state["window"]["at"], [200, 160])

    def test_help_ignores_an_anchor_from_another_session(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            bindir = Path(tmp) / "bin"
            bindir.mkdir()
            hyprctl = bindir / "hyprctl"
            hyprctl.write_text(FAKE_HYPRCTL, encoding="utf-8")
            hyprctl.chmod(hyprctl.stat().st_mode | stat.S_IEXEC)
            state_path = Path(tmp) / "state.json"
            state_home = Path(tmp) / "state"
            anchor_dir = state_home / "omarchy-safe-update"
            anchor_dir.mkdir(parents=True)
            (anchor_dir / "help-anchor.json").write_text(json.dumps({"x": 10, "y": 40, "session": 1}), encoding="utf-8")
            (anchor_dir / "fit-session").write_text("2", encoding="utf-8")
            state_path.write_text(
                json.dumps(
                    {
                        "window": {
                            "title": "Omarchy Safe Update",
                            "address": "0xabc",
                            "monitor": 0,
                            "at": [200, 160],
                            "size": [920, 500],
                        },
                        "monitor": {
                            "id": 0,
                            "x": 0,
                            "y": 0,
                            "width": 1366,
                            "height": 768,
                            "scale": 1,
                            "transform": 0,
                            "reserved": [0, 20, 0, 0],
                        },
                        "resize_to": [920, 500],
                        "dispatches": [],
                    }
                ),
                encoding="utf-8",
            )
            env = os.environ.copy()
            env["PATH"] = str(bindir) + os.pathsep + env.get("PATH", "")
            env["OSU_FIT_STATE"] = str(state_path)
            env["XDG_STATE_HOME"] = str(state_home)
            result = subprocess.run(
                [sys.executable, str(FIT), "920", "500", "help", "2"],
                check=False,
                capture_output=True,
                text=True,
                env=env,
            )
            self.assertEqual(result.returncode, 0, result.stderr)
            state = json.loads(state_path.read_text(encoding="utf-8"))
            self.assertEqual(state["window"]["at"], [200, 160])

    def test_stale_fit_session_does_not_move_the_window(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            bindir = Path(tmp) / "bin"
            bindir.mkdir()
            hyprctl = bindir / "hyprctl"
            hyprctl.write_text(FAKE_HYPRCTL, encoding="utf-8")
            hyprctl.chmod(hyprctl.stat().st_mode | stat.S_IEXEC)
            state_path = Path(tmp) / "state.json"
            state_home = Path(tmp) / "state"
            state_path.write_text(
                json.dumps(
                    {
                        "window": {
                            "title": "Omarchy Safe Update",
                            "address": "0xabc",
                            "monitor": 0,
                            "at": [200, 160],
                            "size": [920, 500],
                        },
                        "monitor": {
                            "id": 0,
                            "x": 0,
                            "y": 0,
                            "width": 1366,
                            "height": 768,
                            "scale": 1,
                            "transform": 0,
                            "reserved": [0, 20, 0, 0],
                        },
                        "resize_to": [920, 653],
                        "dispatches": [],
                    }
                ),
                encoding="utf-8",
            )
            env = os.environ.copy()
            env["PATH"] = str(bindir) + os.pathsep + env.get("PATH", "")
            env["OSU_FIT_STATE"] = str(state_path)
            env["XDG_STATE_HOME"] = str(state_home)
            bumped = subprocess.run(
                [sys.executable, str(FIT), "session", "2"],
                check=False,
                capture_output=True,
                text=True,
                env=env,
            )
            self.assertEqual(bumped.returncode, 0, bumped.stderr)
            stale = subprocess.run(
                [sys.executable, str(FIT), "920", "653", "grow", "1"],
                check=False,
                capture_output=True,
                text=True,
                env=env,
            )
            self.assertEqual(stale.returncode, 3, stale.stderr)
            state = json.loads(state_path.read_text(encoding="utf-8"))
            self.assertEqual(state["window"]["at"], [200, 160])
            self.assertEqual(state["window"]["size"], [920, 500])
            self.assertEqual(state["dispatches"], [])

    def test_back_after_help_keeps_the_centered_top_edge(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            bindir = Path(tmp) / "bin"
            bindir.mkdir()
            hyprctl = bindir / "hyprctl"
            hyprctl.write_text(FAKE_HYPRCTL, encoding="utf-8")
            hyprctl.chmod(hyprctl.stat().st_mode | stat.S_IEXEC)
            state_path = Path(tmp) / "state.json"
            monitor = {
                "id": 0,
                "x": 0,
                "y": 0,
                "width": 1366,
                "height": 768,
                "scale": 1,
                "transform": 0,
                "reserved": [0, 20, 0, 0],
            }
            state_path.write_text(
                json.dumps(
                    {
                        "window": {
                            "title": "Omarchy Safe Update",
                            "address": "0xabc",
                            "monitor": 0,
                            "at": [223, 160],
                            "size": [920, 468],
                        },
                        "monitor": monitor,
                        "resize_to": [920, 653],
                        "dispatches": [],
                    }
                ),
                encoding="utf-8",
            )
            env = os.environ.copy()
            env["PATH"] = str(bindir) + os.pathsep + env.get("PATH", "")
            env["OSU_FIT_STATE"] = str(state_path)
            env["XDG_STATE_HOME"] = str(Path(tmp) / "state")
            opened = subprocess.run(
                [sys.executable, str(FIT), "session", "1"],
                check=False,
                capture_output=True,
                text=True,
                env=env,
            )
            self.assertEqual(opened.returncode, 0, opened.stderr)
            helped = subprocess.run(
                [sys.executable, str(FIT), "920", "653", "help-start", "1"],
                check=False,
                capture_output=True,
                text=True,
                env=env,
            )
            self.assertEqual(helped.returncode, 0, helped.stderr)
            state = json.loads(state_path.read_text(encoding="utf-8"))
            self.assertEqual(state["window"]["at"], [223, 160])
            self.assertEqual(state["window"]["size"], [920, 608])
            state["resize_to"] = [920, 653]
            state_path.write_text(json.dumps(state), encoding="utf-8")
            restored = subprocess.run(
                [sys.executable, str(FIT), "920", "653", "restore", "1"],
                check=False,
                capture_output=True,
                text=True,
                env=env,
            )
            self.assertEqual(restored.returncode, 0, restored.stderr)
            state = json.loads(state_path.read_text(encoding="utf-8"))
            self.assertEqual(state["window"]["at"], [223, 160])
            state["resize_to"] = [920, 468]
            state_path.write_text(json.dumps(state), encoding="utf-8")
            shrunk = subprocess.run(
                [sys.executable, str(FIT), "920", "468", "grow", "1"],
                check=False,
                capture_output=True,
                text=True,
                env=env,
            )
            self.assertEqual(shrunk.returncode, 0, shrunk.stderr)
            state = json.loads(state_path.read_text(encoding="utf-8"))
            self.assertEqual(state["window"]["at"], [223, 160])
            self.assertEqual(state["window"]["size"], [920, 468])

    def test_check_growth_keeps_the_centered_top_edge_and_caps_height(self) -> None:
        result, state = self.run_fit(
            (223, 143),
            (920, 468),
            (920, 653),
            monitor={
                "id": 0,
                "x": 0,
                "y": 0,
                "width": 1366,
                "height": 768,
                "scale": 1,
                "transform": 0,
                "reserved": [0, 20, 0, 0],
            },
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(state["window"]["at"], [223, 143])
        self.assertEqual(state["window"]["size"][1], 768 - 143)
        self.assertLessEqual(state["window"]["at"][1] + state["window"]["size"][1], 768)
        self.assertGreaterEqual(state["window"]["at"][1], 20)

    def test_open_and_close_keep_the_same_rounded_position(self) -> None:
        opened, state = self.run_fit((243.4, 65.4), (580, 538), (580, 653))
        self.assertEqual(opened.returncode, 0, opened.stderr)
        self.assertEqual(state["window"]["at"], [243, 65])
        closed, state = self.run_fit(tuple(state["window"]["at"]), (580, 653), (580, 538))
        self.assertEqual(closed.returncode, 0, closed.stderr)
        self.assertEqual(state["window"]["at"], [243, 65])


if __name__ == "__main__":
    unittest.main()
