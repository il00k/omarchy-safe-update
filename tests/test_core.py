from __future__ import annotations

import json
import os
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "lib"))
sys.path.insert(0, str(ROOT / "tests"))

from helpers import TempHome
from osu.config import DEFAULTS, load
from osu.conditions import battery_state, evaluate_wait, metered_state
from osu.flow import omarchy_update_argv
from osu.quiet import in_quiet_hours, should_notify
from osu.risk import classify
from osu.state import default_state, load_state, public_status
from osu.timer import MARKER, unmanaged_units, write_units
from osu.validate import valid_http_url, valid_process


class ConfigTests(unittest.TestCase):
    def test_default_mode_is_notify(self) -> None:
        self.assertEqual(DEFAULTS["mode"], "notify")

    def test_automatic_mode_is_locked(self) -> None:
        with TempHome() as env:
            path = env.home / ".config" / "omarchy-safe-update" / "config.toml"
            path.parent.mkdir(parents=True)
            path.write_text('mode = "automatic"\n', encoding="utf-8")
            with self.assertRaises(Exception):
                load(path)

    def test_rejects_bad_process_name(self) -> None:
        with TempHome() as env:
            path = env.home / ".config" / "omarchy-safe-update" / "config.toml"
            path.parent.mkdir(parents=True)
            path.write_text('[wait]\nprocesses = ["bad name"]\n', encoding="utf-8")
            with self.assertRaises(Exception):
                load(path)


class GuardTests(unittest.TestCase):
    def test_unknown_battery_waits(self) -> None:
        with TempHome():
            os.environ["OSU_POWER_SUPPLY_DIR"] = "/no/such/power"
            self.assertEqual(battery_state(), "unknown")
            reasons = evaluate_wait(load())
            self.assertTrue(any("battery status" in item for item in reasons))

    def test_nmcli_unknown_is_not_treated_as_unmetered(self) -> None:
        with TempHome() as env:
            os.environ.pop("OSU_METERED", None)
            script = env.root / "nmcli"
            script.write_text("#!/bin/sh\necho 'GENERAL.METERED: unknown'\n", encoding="utf-8")
            script.chmod(0o755)
            os.environ["OSU_NMCLI"] = str(script)
            self.assertEqual(metered_state(), "unknown")

    def test_nmcli_guessed_no_with_loopback_unknown_is_unmetered(self) -> None:
        with TempHome() as env:
            os.environ.pop("OSU_METERED", None)
            script = env.root / "nmcli"
            script.write_text(
                "#!/bin/sh\n"
                "echo 'GENERAL.METERED: unknown'\n"
                "echo 'GENERAL.METERED: no (guessed)'\n",
                encoding="utf-8",
            )
            script.chmod(0o755)
            os.environ["OSU_NMCLI"] = str(script)
            self.assertEqual(metered_state(), "no")

    def test_unknown_metered_waits(self) -> None:
        with TempHome():
            os.environ["OSU_METERED"] = "maybe"
            self.assertEqual(metered_state(), "unknown")
            reasons = evaluate_wait(load())
            self.assertTrue(any("metered-network" in item for item in reasons))

    def test_desktop_on_ac_does_not_wait_for_battery(self) -> None:
        with TempHome():
            self.assertEqual(battery_state(), "ac")


class StatusTests(unittest.TestCase):
    def test_does_not_say_up_to_date_before_first_check(self) -> None:
        state = default_state()
        self.assertEqual(state["label"], "Not checked yet")
        self.assertFalse(state["checked"])
        self.assertNotIn("up to date", state["detail"].lower())

    def test_waybar_colors_are_only_blue_orange_gray(self) -> None:
        status = public_status(default_state())
        self.assertIn(status["color"], {"blue", "orange", "gray"})


class AccessibilityTests(unittest.TestCase):
    def _write(self, env: TempHome, body: str) -> None:
        path = env.home / ".config" / "omarchy-safe-update" / "config.toml"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(body, encoding="utf-8")

    BOOL_OPTIONS = (
        "status_text_labels",
        "high_contrast",
        "distinct_shapes",
        "large_text",
        "plain_notifications",
        "reduced_motion",
    )

    def _assert_all_off(self, access: dict) -> None:
        self.assertEqual(access["color_palette"], "theme")
        for key in self.BOOL_OPTIONS:
            self.assertIs(access[key], False, key)
        self.assertEqual(set(access), {"color_palette", *self.BOOL_OPTIONS})

    def test_default_palette_follows_theme(self) -> None:
        self._assert_all_off(DEFAULTS["accessibility"])

    def test_fresh_install_has_every_accessibility_option_off(self) -> None:
        from osu.accessibility import settings

        shipped = Path(__file__).resolve().parents[1] / "share" / "config.toml"
        with TempHome():
            cfg = load()  # no config file at all
            self._assert_all_off(cfg["accessibility"])
            self._assert_all_off(settings(cfg))
        with TempHome() as env:
            self._write(env, shipped.read_text(encoding="utf-8"))
            cfg = load()  # the template install.sh copies
            self._assert_all_off(cfg["accessibility"])
            self._assert_all_off(settings(cfg))
        self._assert_all_off(settings({}))

    def test_status_never_relies_on_color_alone(self) -> None:
        from osu.accessibility import bar_text, settings

        off = settings({})
        on = {**off, "distinct_shapes": True, "status_text_labels": True}
        for look in (off, on):
            texts = {color: bar_text("Updates ready", color, look) for color in ("blue", "orange", "gray")}
            for text in texts.values():
                shape, _, rest = text.partition(" ")
                self.assertTrue(shape and not shape.isalnum(), text)
                self.assertIn("Updates ready", rest)
            # Each color has its own shape, so meaning survives without color.
            self.assertEqual(len({t.split(" ")[0] for t in texts.values()}), 3)

    def test_colorblind_palette_toggle(self) -> None:
        with TempHome() as env:
            self._write(env, '[accessibility]\ncolor_palette = "colorblind-safe"\n')
            self.assertEqual(load()["accessibility"]["color_palette"], "colorblind-safe")

    def test_rejects_unknown_palette(self) -> None:
        with TempHome() as env:
            self._write(env, '[accessibility]\ncolor_palette = "neon"\n')
            with self.assertRaises(Exception):
                load()

    def test_status_text_labels_toggle(self) -> None:
        from osu.accessibility import bar_text, settings

        with TempHome() as env:
            self._write(env, "[accessibility]\nstatus_text_labels = false\n")
            self.assertEqual(bar_text("Updates ready", "blue", settings(load())), "▴ Updates ready")
            self._write(env, "[accessibility]\nstatus_text_labels = true\n")
            look = settings(load())
            self.assertTrue(look["status_text_labels"])
            self.assertEqual(bar_text("Updates ready", "orange", look), "▪ Updates ready (attention)")

    def test_high_contrast_toggle(self) -> None:
        with TempHome() as env:
            self._write(env, "[accessibility]\nhigh_contrast = true\n")
            self.assertTrue(load()["accessibility"]["high_contrast"])

    def test_distinct_shapes_toggle(self) -> None:
        from osu.accessibility import bar_text, settings

        with TempHome() as env:
            self._write(env, "[accessibility]\ndistinct_shapes = true\n")
            look = settings(load())
            self.assertTrue(look["distinct_shapes"])
            self.assertEqual(bar_text("Updates ready", "blue", look), "▲ Updates ready")
            self._write(env, "[accessibility]\ndistinct_shapes = false\n")
            self.assertEqual(bar_text("Updates ready", "blue", settings(load())), "▴ Updates ready")

    def test_large_text_toggle(self) -> None:
        with TempHome() as env:
            self._write(env, "[accessibility]\nlarge_text = true\n")
            self.assertTrue(load()["accessibility"]["large_text"])

    def test_plain_notifications_toggle(self) -> None:
        from osu.accessibility import notification_text, settings

        with TempHome() as env:
            self._write(env, "[accessibility]\nplain_notifications = true\n")
            headline, body = notification_text("Updates ready", "3 packages are waiting", settings(load()))
            self.assertTrue(headline.startswith("Safe Update:"))
            self.assertTrue(body.endswith("."))
            self._write(env, "[accessibility]\nplain_notifications = false\n")
            headline, body = notification_text("Updates ready", "3 packages are waiting", settings(load()))
            self.assertEqual(headline, "Updates ready")

    def test_reduced_motion_toggle(self) -> None:
        with TempHome() as env:
            self._write(env, "[accessibility]\nreduced_motion = true\n")
            self.assertTrue(load()["accessibility"]["reduced_motion"])

    def test_ryan_profile_enables_colorblind_palette(self) -> None:
        path = Path(__file__).resolve().parents[1] / "share" / "profiles" / "ryan.toml"
        with TempHome() as env:
            dest = env.home / ".config" / "omarchy-safe-update" / "config.toml"
            dest.parent.mkdir(parents=True, exist_ok=True)
            dest.write_text(path.read_text(encoding="utf-8"), encoding="utf-8")
            cfg = load()
            self.assertEqual(cfg["accessibility"]["color_palette"], "colorblind-safe")
            self.assertTrue(cfg["accessibility"]["status_text_labels"])

    def test_status_json_includes_accessibility(self) -> None:
        from osu.cli import main
        from io import StringIO
        from unittest.mock import patch

        with TempHome():
            buf = StringIO()
            with patch("sys.stdout", buf):
                self.assertEqual(main(["status", "--json"]), 0)
            payload = json.loads(buf.getvalue())
            self.assertEqual(payload["accessibility"]["color_palette"], "theme")
            self.assertIn("bar_text", payload)


class TimerTests(unittest.TestCase):
    def test_refuses_foreign_unit(self) -> None:
        with TempHome() as env:
            unit_dir = env.home / ".config" / "systemd" / "user"
            unit_dir.mkdir(parents=True)
            foreign = unit_dir / "omarchy-safe-update.timer"
            foreign.write_text("[Timer]\nOnCalendar=daily\n", encoding="utf-8")
            self.assertTrue(unmanaged_units())
            with self.assertRaises(FileExistsError):
                write_units(load())

    def test_writes_managed_units_from_schedule(self) -> None:
        with TempHome() as env:
            cfg = load()
            cfg["schedule"]["on_calendar"] = "Sun *-*-* 14:00:00"
            write_units(cfg)
            timer = env.home / ".config" / "systemd" / "user" / "omarchy-safe-update.timer"
            text = timer.read_text(encoding="utf-8")
            self.assertTrue(text.startswith(MARKER))
            self.assertIn("OnCalendar=Sun *-*-* 14:00:00", text)
            retry = env.home / ".config" / "systemd" / "user" / "omarchy-safe-update-retry.timer"
            retry_text = retry.read_text(encoding="utf-8")
            self.assertIn("OnActiveSec=15min", retry_text)
            self.assertNotIn("OnBootSec=", retry_text)

    def test_retry_timer_starts_only_when_a_retry_is_needed(self) -> None:
        from osu.timer import apply_schedule, sync_retry_timer

        calls: list[list[str]] = []

        def runner(argv, timeout=20):
            calls.append(list(argv))
            from osu.runner import Result

            return Result(list(argv), 0, "", "")

        with TempHome():
            previous = os.environ.pop("OSU_SKIP_SYSTEMCTL", None)
            try:
                cfg = load()
                ok, _ = apply_schedule(cfg, runner=runner)
                self.assertTrue(ok)
                self.assertIn(["systemctl", "--user", "enable", "--now", "omarchy-safe-update.timer"], calls)
                self.assertIn(["systemctl", "--user", "disable", "--now", "omarchy-safe-update-retry.timer"], calls)
                self.assertNotIn(["systemctl", "--user", "enable", "--now", "omarchy-safe-update-retry.timer"], calls)
                calls.clear()
                sync_retry_timer(True, runner)
                self.assertEqual(calls, [["systemctl", "--user", "enable", "--now", "omarchy-safe-update-retry.timer"]])
            finally:
                if previous is not None:
                    os.environ["OSU_SKIP_SYSTEMCTL"] = previous

    def test_timer_apply_restores_ready_status_after_expired_pause(self) -> None:
        from datetime import timedelta
        from osu.state import iso, load_state, save_state, utcnow
        from osu.timer import apply_schedule

        with TempHome():
            state = load_state()
            state.update(
                {
                    "phase": "paused",
                    "label": "Paused",
                    "color": "gray",
                    "detail": "Updates are paused.",
                    "paused_until": iso(utcnow() - timedelta(minutes=1)),
                    "checked": True,
                    "pending_count": 2,
                    "retry_needed": False,
                }
            )
            save_state(state)
            ok, _ = apply_schedule(load())
            self.assertTrue(ok)
            restored = load_state()
            self.assertEqual(restored["phase"], "ready")
            self.assertEqual(restored["label"], "Updates ready")
            self.assertNotIn("paused", restored["detail"].lower())

    def test_expired_pause_keeps_failed_status_and_risk_color(self) -> None:
        from osu.flow import clear_expired_pause, pause
        from osu.state import load_state, save_state

        with TempHome():
            state = load_state()
            state.update(
                {
                    "phase": "failed",
                    "label": "Needs attention",
                    "color": "orange",
                    "detail": "Health checks failed. Rollback is available.",
                    "checked": True,
                    "pending_count": 2,
                    "last_result": "health_failed",
                    "risk": "high",
                }
            )
            save_state(state)
            pause("1d")
            paused = load_state()
            paused["paused_until"] = "2000-01-01T00:00:00+00:00"
            save_state(paused)
            restored = clear_expired_pause(load_state())
            self.assertEqual(restored["phase"], "failed")
            self.assertEqual(restored["label"], "Needs attention")
            self.assertIn("Rollback", restored["detail"])

            ready = load_state()
            ready.update(
                {
                    "phase": "paused",
                    "paused_until": "2000-01-01T00:00:00+00:00",
                    "paused_from": {
                        "phase": "ready",
                        "label": "Updates ready",
                        "color": "orange",
                        "detail": "This update touches the kernel.",
                        "last_result": "",
                    },
                    "pending_count": 1,
                    "risk": "high",
                }
            )
            save_state(ready)
            restored = clear_expired_pause(load_state())
            self.assertEqual(restored["color"], "orange")
            self.assertEqual(restored["phase"], "ready")

    def test_second_pause_keeps_the_original_status(self) -> None:
        from osu.flow import clear_expired_pause, pause
        from osu.state import load_state, save_state

        with TempHome():
            state = load_state()
            state.update(
                {
                    "phase": "failed",
                    "label": "Needs attention",
                    "color": "orange",
                    "detail": "Health checks failed. Rollback is available.",
                    "checked": True,
                    "last_result": "health_failed",
                }
            )
            save_state(state)
            pause("1d")
            pause("1w")
            paused = load_state()
            paused["paused_until"] = "2000-01-01T00:00:00+00:00"
            save_state(paused)
            restored = clear_expired_pause(load_state())
            self.assertEqual(restored["phase"], "failed")
            self.assertIn("Rollback", restored["detail"])

    def test_expired_pause_does_not_restore_a_cleared_approval(self) -> None:
        from osu.flow import clear_expired_pause, pause
        from osu.state import load_state, save_state

        with TempHome():
            state = load_state()
            state.update(
                {
                    "phase": "waiting",
                    "label": "Waiting",
                    "color": "orange",
                    "detail": "Waiting: on battery",
                    "checked": True,
                    "pending_count": 2,
                    "approved_at": "2026-12-30T12:00:00+00:00",
                }
            )
            save_state(state)
            pause("1d")
            paused = load_state()
            self.assertEqual(paused.get("approved_at"), "")
            paused["paused_until"] = "2000-01-01T00:00:00+00:00"
            save_state(paused)
            restored = clear_expired_pause(load_state())
            self.assertEqual(restored["phase"], "ready")
            self.assertNotEqual(restored["label"], "Waiting")

    def test_expired_pause_keeps_a_deferred_check_waiting(self) -> None:
        from osu.flow import clear_expired_pause, pause
        from osu.state import load_state, save_state

        with TempHome():
            state = load_state()
            state.update(
                {
                    "phase": "waiting",
                    "label": "Waiting",
                    "color": "orange",
                    "detail": "Waiting: on battery",
                    "waiting_for": ["on battery"],
                    "checked": True,
                    "retry_needed": True,
                    "approved_at": "",
                }
            )
            save_state(state)
            pause("1d")
            paused = load_state()
            paused["paused_until"] = "2000-01-01T00:00:00+00:00"
            save_state(paused)
            restored = clear_expired_pause(load_state())
            self.assertEqual(restored["phase"], "waiting")
            self.assertEqual(restored["label"], "Waiting")
            self.assertIn("battery", restored["detail"])

    def test_failed_timer_apply_keeps_timers_disabled(self) -> None:
        from osu.paths import timers_disabled_flag
        from osu.timer import apply_schedule, disable_timers

        def runner(argv, timeout=20):
            from osu.runner import Result

            if "enable" in argv:
                return Result(list(argv), 1, "", "enable failed")
            return Result(list(argv), 0, "", "")

        with TempHome():
            previous = os.environ.pop("OSU_SKIP_SYSTEMCTL", None)
            try:
                disable_timers(runner)
                ok, detail = apply_schedule(load(), runner=runner)
                self.assertFalse(ok)
                self.assertIn("enable failed", detail)
                self.assertTrue(timers_disabled_flag().is_file())
            finally:
                if previous is not None:
                    os.environ["OSU_SKIP_SYSTEMCTL"] = previous

    def test_timer_apply_disables_again_if_state_lock_fails_after_enable(self) -> None:
        from unittest.mock import patch
        from osu.paths import timers_disabled_flag
        from osu.timer import apply_schedule, disable_timers

        calls: list[list[str]] = []

        def runner(argv, timeout=20):
            calls.append(list(argv))
            from osu.runner import Result

            return Result(list(argv), 0, "", "")

        with TempHome():
            previous = os.environ.pop("OSU_SKIP_SYSTEMCTL", None)
            try:
                disable_timers(runner)
                calls.clear()
                real_lock = __import__("osu.state", fromlist=["exclusive_lock"]).exclusive_lock
                seen = {"count": 0}

                def flaky_lock(timeout=30):
                    seen["count"] += 1
                    if seen["count"] > 1:
                        raise TimeoutError("another omarchy-safe-update run is in progress")
                    return real_lock(timeout)

                with patch("osu.state.exclusive_lock", flaky_lock):
                    ok, detail = apply_schedule(load(), runner=runner)
                self.assertFalse(ok)
                self.assertIn("in progress", detail)
                self.assertTrue(timers_disabled_flag().is_file())
                self.assertIn(["systemctl", "--user", "disable", "--now", "omarchy-safe-update.timer"], calls)
            finally:
                if previous is not None:
                    os.environ["OSU_SKIP_SYSTEMCTL"] = previous

    def test_failed_apply_does_not_disable_timers_that_were_already_on(self) -> None:
        from unittest.mock import patch
        from osu.timer import apply_schedule

        calls: list[list[str]] = []

        def runner(argv, timeout=20):
            calls.append(list(argv))
            from osu.runner import Result

            return Result(list(argv), 0, "", "")

        with TempHome():
            previous = os.environ.pop("OSU_SKIP_SYSTEMCTL", None)
            try:
                real_lock = __import__("osu.state", fromlist=["exclusive_lock"]).exclusive_lock
                seen = {"count": 0}

                def flaky_lock(timeout=30):
                    seen["count"] += 1
                    if seen["count"] > 1:
                        raise TimeoutError("another omarchy-safe-update run is in progress")
                    return real_lock(timeout)

                with patch("osu.state.exclusive_lock", flaky_lock):
                    ok, _ = apply_schedule(load(), runner=runner)
                self.assertFalse(ok)
                self.assertNotIn(["systemctl", "--user", "disable", "--now", "omarchy-safe-update.timer"], calls)
            finally:
                if previous is not None:
                    os.environ["OSU_SKIP_SYSTEMCTL"] = previous

    def test_disabled_timers_stay_disabled_when_a_retry_is_needed(self) -> None:
        from osu.timer import disable_timers, sync_retry_timer

        calls: list[list[str]] = []

        def runner(argv, timeout=20):
            calls.append(list(argv))
            from osu.runner import Result

            return Result(list(argv), 0, "", "")

        with TempHome():
            previous = os.environ.pop("OSU_SKIP_SYSTEMCTL", None)
            try:
                disable_timers(runner)
                from osu.paths import timers_disabled_flag

                self.assertTrue(timers_disabled_flag().is_file())
                calls.clear()
                sync_retry_timer(True, runner)
                self.assertEqual(
                    calls,
                    [["systemctl", "--user", "disable", "--now", "omarchy-safe-update-retry.timer"]],
                )
            finally:
                if previous is not None:
                    os.environ["OSU_SKIP_SYSTEMCTL"] = previous


class MiscTests(unittest.TestCase):
    def test_omarchy_update_flags(self) -> None:
        argv = omarchy_update_argv()
        self.assertEqual(argv, ["omarchy", "update"])
        self.assertNotIn("--noconfirm", argv)
        self.assertNotIn("-y", argv)

    def test_quiet_hours_hold_routine_notices(self) -> None:
        cfg = load.__defaults__ and DEFAULTS
        from datetime import datetime

        night = datetime(2026, 12, 30, 23, 0)
        self.assertTrue(in_quiet_hours(DEFAULTS, night))
        self.assertFalse(should_notify(DEFAULTS, "ready", night))
        self.assertTrue(should_notify(DEFAULTS, "health_failed", night))

    def test_risk_and_validators(self) -> None:
        risk, _ = classify(["linux-omarchy 1.0"])
        self.assertEqual(risk, "high")
        self.assertTrue(valid_process("firefox"))
        self.assertFalse(valid_process("bad name"))
        self.assertTrue(valid_http_url("https://example.com/health"))
        self.assertFalse(valid_http_url("file:///etc/passwd"))


if __name__ == "__main__":
    unittest.main()
