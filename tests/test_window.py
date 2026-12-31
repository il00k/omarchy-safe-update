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
        self.assertEqual(icon_state({"phase": "paused", "label": "Paused", "package_count": 3}), "current")
        self.assertEqual(icon_state({"phase": "checking", "label": "Checking", "package_count": 2}), "current")
        self.assertEqual(icon_state({"phase": "paused", "label": "Paused", "retry_needed": True, "package_count": 3}), "current")
        self.assertEqual(icon_state({"phase": "idle", "label": "No updates", "package_count": 0, "categories": {"plugins": ["crmne.omastats", "io.github.il00k.omakeel"]}}), "updates")
        self.assertEqual(icon_glyph({"phase": "idle", "label": "No updates", "package_count": 0, "categories": {"plugins": ["crmne.omastats"]}}), "▲")
        self.assertEqual(icon_state({"phase": "idle", "label": "No updates", "package_count": 0, "categories": {"themes": ["nord"]}}), "updates")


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
            self.assertIn("last_check", payload)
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

    def test_save_keeps_health_checks_and_disabled_timers(self) -> None:
        from osu.config import save_values
        from osu.paths import config_file, timers_disabled_flag

        with TempHome() as env:
            path = config_file()
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(
                'mode = "download"\n\n[schedule]\non_calendar = "*-*-* 09:00:00"\n\n'
                '[[health.checks]]\ntype = "service"\nname = "pipewire"\nuser = true\nrequired = false\n',
                encoding="utf-8",
            )
            flag = timers_disabled_flag()
            flag.parent.mkdir(parents=True, exist_ok=True)
            flag.write_text("1\n", encoding="utf-8")
            save_values(
                {
                    "accessibility.high_contrast": "true",
                    "schedule.on_calendar": "*-*-* 10:00:00",
                }
            )
            cfg = load()
            self.assertEqual(cfg["mode"], "download")
            self.assertEqual(cfg["health"]["checks"][0]["name"], "pipewire")
            self.assertTrue(flag.exists())
            self.assertEqual(cfg["schedule"]["on_calendar"], "*-*-* 10:00:00")

    def test_failed_schedule_apply_can_be_retried(self) -> None:
        from osu.config import ConfigError, save_values
        from osu.paths import config_file

        with TempHome():
            save_values({"schedule.on_calendar": "*-*-* 09:00:00"})
            with patch("osu.timer.apply_schedule", return_value=(False, "timer apply failed")):
                with self.assertRaises(ConfigError):
                    save_values({"schedule.on_calendar": "*-*-* 11:00:00"})
            self.assertEqual(load()["schedule"]["on_calendar"], "*-*-* 09:00:00")
            self.assertIn("09:00:00", config_file().read_text(encoding="utf-8"))

    def test_failed_schedule_apply_restores_timer_units(self) -> None:
        from osu.config import ConfigError, save_values
        from osu.paths import systemd_user_dir
        from osu.timer import apply_schedule

        with TempHome():
            save_values({"schedule.on_calendar": "*-*-* 10:00:00"})
            timer_path = systemd_user_dir() / "omarchy-safe-update.timer"
            self.assertIn("OnCalendar=*-*-* 10:00:00", timer_path.read_text(encoding="utf-8"))

            def failing(cfg, **kwargs):
                apply_schedule(cfg, **kwargs)
                return False, "timer apply failed"

            with patch("osu.timer.apply_schedule", side_effect=failing):
                with self.assertRaises(ConfigError):
                    save_values({"schedule.on_calendar": "*-*-* 11:00:00"})
            text = timer_path.read_text(encoding="utf-8")
            self.assertIn("OnCalendar=*-*-* 10:00:00", text)
            self.assertNotIn("11:00:00", text)
            self.assertEqual(load()["schedule"]["on_calendar"], "*-*-* 10:00:00")

    def test_unrelated_save_ignores_foreign_timer_units(self) -> None:
        from osu.config import save_values

        with TempHome() as env:
            unit_dir = env.home / ".config" / "systemd" / "user"
            unit_dir.mkdir(parents=True)
            foreign = unit_dir / "omarchy-safe-update.timer"
            foreign.write_text("[Timer]\nOnCalendar=daily\n", encoding="utf-8")
            save_values({"mode": "approve"})
            self.assertEqual(load()["mode"], "approve")
            self.assertEqual(foreign.read_text(encoding="utf-8"), "[Timer]\nOnCalendar=daily\n")

    def test_invalid_batch_save_changes_nothing(self) -> None:
        from osu.config import ConfigError, save_values

        with TempHome():
            set_value("mode", "notify")
            with self.assertRaises(ConfigError):
                save_values({"mode": "approve", "accessibility.color_palette": "neon"})
            self.assertEqual(load()["mode"], "notify")

    def test_download_mode_can_return_to_notify(self) -> None:
        from osu.config import save_values
        from osu.menu import show_settings
        from osu.paths import config_file

        with TempHome():
            save_values({"mode": "download"})
            self.assertEqual(load()["mode"], "download")
            save_values({"mode": "notify"})
            self.assertEqual(load()["mode"], "notify")
            self.assertIn('mode = "notify"', config_file().read_text(encoding="utf-8"))

            answers = iter(["3", "1", "6"])
            show_settings(lambda _prompt: next(answers))
            self.assertEqual(load()["mode"], "notify")

    def test_config_set_cli(self) -> None:
        with TempHome():
            os.environ["OSU_SKIP_SYSTEMCTL"] = "1"
            try:
                self.assertEqual(main(["config", "set", "mode", "notify"]), 0)
                self.assertEqual(load()["mode"], "notify")
            finally:
                os.environ.pop("OSU_SKIP_SYSTEMCTL", None)


class SuccessNoticeTests(unittest.TestCase):
    def test_finished_update_keeps_plugin_notices(self) -> None:
        from osu.flow import _kept_notices

        kept = _kept_notices(
            {"categories": {"system": ["linux"], "plugins": ["example.plugin"], "themes": ["night"]}},
            {"categories": {"plugins": False, "themes": True}},
        )
        self.assertEqual(kept["system"], [])
        self.assertEqual(kept["plugins"], ["example.plugin"])
        self.assertEqual(kept["themes"], [])
        installed = _kept_notices(
            {"categories": {"system": ["linux"], "plugins": ["example.plugin"], "themes": ["night"]}},
            {"categories": {"plugins": True, "themes": True}},
        )
        self.assertEqual(installed["plugins"], [])
        self.assertEqual(installed["themes"], [])


class LaunchTests(unittest.TestCase):
    def test_terminal_launcher_keeps_the_command(self) -> None:
        with patch("osu.launch.which", side_effect=lambda name: "/usr/bin/omarchy-launch-terminal" if name == "omarchy-launch-terminal" else None):
            argv = terminal_argv(["omarchy-safe-update", "approve", "--yes"])
        self.assertEqual(argv, ["omarchy-launch-terminal", "omarchy-safe-update", "approve", "--yes"])

    def test_menu_launcher_does_not_wait_for_a_key(self) -> None:
        def fake_which(name: str) -> str | None:
            if name in {"omarchy-launch-floating-terminal-with-presentation", "omarchy-launch-terminal"}:
                return "/usr/bin/" + name
            return None

        with patch("osu.launch.which", side_effect=fake_which):
            argv = terminal_argv(["omarchy-safe-update", "menu"], presentation=False)
        self.assertEqual(argv[0], "omarchy-launch-terminal")

    def test_window_command_does_not_need_tk(self) -> None:
        import builtins
        from osu.launch import open_window

        real_import = builtins.__import__

        def blocked(name, *args, **kwargs):
            if name == "tkinter" or name.startswith("tkinter."):
                raise ImportError("tkinter blocked")
            return real_import(name, *args, **kwargs)

        with patch("osu.launch.open_bar_popup", return_value=False), patch(
            "osu.launch.open_terminal", return_value=0
        ) as opened, patch("builtins.__import__", side_effect=blocked):
            self.assertEqual(open_window(), 0)
        opened.assert_called_once()
        self.assertEqual(opened.call_args.kwargs.get("presentation"), False)

    def test_popup_launch_requires_an_ok_reply(self) -> None:
        from osu.launch import open_bar_popup

        missing = type("Reply", (), {"returncode": 0, "stdout": "Target not found.\n", "stderr": ""})()
        opened = type("Reply", (), {"returncode": 0, "stdout": "ok\n", "stderr": ""})()
        with patch("osu.launch.which", return_value="/usr/bin/omarchy-shell"), patch(
            "osu.launch.subprocess.run", return_value=missing
        ):
            self.assertFalse(open_bar_popup())
        with patch("osu.launch.which", return_value="/usr/bin/omarchy-shell"), patch(
            "osu.launch.subprocess.run", return_value=opened
        ):
            self.assertTrue(open_bar_popup())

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
