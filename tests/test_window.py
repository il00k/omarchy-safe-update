from __future__ import annotations

import json
import os
import unittest
from io import StringIO
from unittest.mock import patch

from helpers import TempHome
from osu.accessibility import icon_glyph, icon_state
from osu.cli import main
from osu.config import load, set_value
from osu.launch import terminal_argv
from osu.state import load_state, public_status, save_state


class IconStateTests(unittest.TestCase):
    def test_shapes_cover_the_four_states(self) -> None:
        self.assertEqual(icon_glyph({"phase": "idle", "label": "No updates", "package_count": 0}), "●")
        self.assertEqual(icon_glyph({"phase": "ready", "label": "Updates ready", "package_count": 2}), "▲")
        self.assertEqual(icon_glyph({"phase": "waiting", "label": "Waiting", "retry_needed": True}), "◆")
        self.assertEqual(icon_glyph({"phase": "failed", "label": "Check failed"}), "■")
        self.assertEqual(icon_state({"phase": "idle", "label": "No system updates", "package_count": 0}), "current")


class StatusPayloadTests(unittest.TestCase):
    def test_status_json_lists_packages_and_plugins(self) -> None:
        with TempHome():
            state = load_state()
            state["packages"] = ["linux 1 -> 2"]
            state["pending_count"] = 1
            state["phase"] = "ready"
            state["label"] = "Updates ready"
            state["categories"] = {"system": ["linux 1 -> 2"], "plugins": ["example.plugin"]}
            save_state(state)
            buf = StringIO()
            with patch("sys.stdout", buf):
                self.assertEqual(main(["status", "--json"]), 0)
            payload = json.loads(buf.getvalue())
            self.assertEqual(payload["packages"], ["linux 1 -> 2"])
            self.assertEqual(payload["categories"]["plugins"], ["example.plugin"])
            self.assertEqual(payload["glyph"], "▲")
            self.assertEqual(payload["mode"], "notify")
            self.assertIn("schedule", payload)
            self.assertEqual(public_status(state)["retry_needed"], False)


class ConfigSetTests(unittest.TestCase):
    def test_settings_window_can_change_mode_schedule_and_palette(self) -> None:
        with TempHome():
            os.environ["OSU_SKIP_SYSTEMCTL"] = "1"
            try:
                set_value("mode", "approve")
                set_value("schedule.on_calendar", "*-*-* 10:30:00")
                set_value("accessibility.color_palette", "colorblind-safe")
                set_value("accessibility.reduced_motion", "true")
                cfg = load()
            finally:
                os.environ.pop("OSU_SKIP_SYSTEMCTL", None)
            self.assertEqual(cfg["mode"], "approve")
            self.assertEqual(cfg["schedule"]["on_calendar"], "*-*-* 10:30:00")
            self.assertEqual(cfg["accessibility"]["color_palette"], "colorblind-safe")
            self.assertTrue(cfg["accessibility"]["reduced_motion"])

    def test_config_set_cli(self) -> None:
        with TempHome():
            os.environ["OSU_SKIP_SYSTEMCTL"] = "1"
            try:
                self.assertEqual(main(["config", "set", "mode", "notify"]), 0)
                self.assertEqual(load()["mode"], "notify")
            finally:
                os.environ.pop("OSU_SKIP_SYSTEMCTL", None)


class LaunchTests(unittest.TestCase):
    def test_terminal_launcher_keeps_the_command(self) -> None:
        with patch("osu.launch.which", side_effect=lambda name: "/usr/bin/omarchy-launch-terminal" if name == "omarchy-launch-terminal" else None):
            argv = terminal_argv(["omarchy-safe-update", "approve", "--yes"])
        self.assertEqual(argv, ["omarchy-launch-terminal", "omarchy-safe-update", "approve", "--yes"])

    def test_presentation_launcher_is_preferred(self) -> None:
        def fake_which(name: str) -> str | None:
            if name == "omarchy-launch-floating-terminal-with-presentation":
                return "/usr/bin/omarchy-launch-floating-terminal-with-presentation"
            return None

        with patch("osu.launch.which", side_effect=fake_which):
            argv = terminal_argv(["omarchy-safe-update", "menu"])
        self.assertEqual(argv[0], "omarchy-launch-floating-terminal-with-presentation")
        self.assertEqual(argv[-1], "menu")


if __name__ == "__main__":
    unittest.main()
