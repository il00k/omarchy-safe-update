from __future__ import annotations

import os
import stat
import sys
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "lib"))
sys.path.insert(0, str(ROOT / "tests"))

from helpers import TempHome
from osu.cli import main
from osu.config import load
from osu.backup import create_backup, restore_config
from osu.check import check_mise
from osu.flow import approve, cancel, check_now, pause, tick
from osu.paths import xdg_config_home
from osu import snapshot
from osu.runner import Result
from osu.state import load_state


def fake_runner(mapping):
    def runner(argv, timeout=60, **kwargs):
        key = argv[0]
        if key in mapping:
            code, out, err = mapping[key]
            return Result(list(argv), code, out, err)
        if argv[:2] in (["sudo", "-n"], ["/usr/bin/sudo", "-n"]):
            return Result(list(argv), 1, "", "a password is required")
        return Result(list(argv), 0, "", "")

    return runner


class FlowTests(unittest.TestCase):
    def test_check_counts_aur_and_mise(self) -> None:
        with TempHome() as env:
            os.environ["OSU_CHECKUPDATES"] = str(env.root / "checkupdates")
            os.environ["OSU_AUR_CHECK"] = str(env.root / "aur")
            os.environ["OSU_MISE_CHECK"] = str(env.root / "mise")
            Path(os.environ["OSU_CHECKUPDATES"]).write_text("#!/bin/sh\necho 'foo 1 -> 2'\n", encoding="utf-8")
            Path(os.environ["OSU_AUR_CHECK"]).write_text("#!/bin/sh\necho 'bar 1 -> 2'\n", encoding="utf-8")
            Path(os.environ["OSU_MISE_CHECK"]).write_text("#!/bin/sh\necho 'node 1 -> 2'\n", encoding="utf-8")
            for name in ("OSU_CHECKUPDATES", "OSU_AUR_CHECK", "OSU_MISE_CHECK"):
                Path(os.environ[name]).chmod(0o755)
            # collect() uses which()/env overrides that call the override as argv[0]
            # through runner. Default runner executes the scripts.
            state = check_now(load(), dry_run=True)
            self.assertGreaterEqual(state["pending_count"], 3)
            self.assertEqual(state["label"], "Updates ready")
            self.assertTrue(state["checked"])

    def test_notify_mode_does_not_download(self) -> None:
        with TempHome() as env:
            script = env.root / "checkupdates"
            script.write_text("#!/bin/sh\necho 'foo 1 -> 2'\n", encoding="utf-8")
            script.chmod(0o755)
            os.environ["OSU_CHECKUPDATES"] = str(script)
            called = env.root / "downloaded"
            env.download_cmd = env.root / "download"
            env.download_cmd.write_text(f"#!/bin/sh\ntouch {called}\n", encoding="utf-8")
            env.download_cmd.chmod(0o755)
            cfg = load()
            self.assertEqual(cfg["mode"], "notify")
            check_now(cfg, dry_run=False)
            self.assertFalse(called.exists())

    def test_download_uses_sudo_n_and_fails_cleanly(self) -> None:
        with TempHome() as env:
            helper = env.root / "helper"
            helper.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
            helper.chmod(0o755)
            from unittest.mock import patch

            from osu.download import download_system

            seen = []

            def runner(argv, timeout=60, **_kwargs):
                seen.append(list(argv))
                return fake_runner({})(argv, timeout=timeout)

            with patch("osu.helper.HELPER_PATH", helper), patch("osu.helper.trusted_helper", return_value=helper):
                ok, detail = download_system(["foo 1 -> 2"], runner=runner, dry_run=False)
            self.assertFalse(ok)
            self.assertIn("sudo -n", detail)
            self.assertEqual(seen, [["/usr/bin/sudo", "-n", str(helper)]])

    def test_approve_runs_mocked_omarchy_update(self) -> None:
        with TempHome() as env:
            mock = env.root / "omarchy-update"
            log = env.root / "update.log"
            mock.write_text(f"#!/bin/sh\necho ran > {log}\n", encoding="utf-8")
            mock.chmod(0o755)
            env.omarchy_update = mock
            os.environ["OSU_CHECKUPDATES"] = str(env.root / "checkupdates")
            Path(os.environ["OSU_CHECKUPDATES"]).write_text("#!/bin/sh\necho 'foo 1 -> 2'\n", encoding="utf-8")
            Path(os.environ["OSU_CHECKUPDATES"]).chmod(0o755)
            # Pretend snapper exists by skipping snapshot requirement.
            cfg = load()
            cfg["backup"]["require_snapshot"] = False
            cfg["health"]["network"] = False
            cfg["health"]["display"] = False
            cfg["health"]["shell"] = False
            cfg["health"]["retry_seconds"] = 0
            cfg["wait"]["enabled"] = False
            check_now(cfg, dry_run=True)
            state = approve(cfg, assume_yes=True, dry_run=False)
            self.assertTrue(log.exists())
            self.assertEqual(state["last_result"], "ok")

    def test_cancel_before_install(self) -> None:
        with TempHome() as env:
            os.environ["OSU_CHECKUPDATES"] = str(env.root / "checkupdates")
            Path(os.environ["OSU_CHECKUPDATES"]).write_text("#!/bin/sh\necho 'foo 1 -> 2'\n", encoding="utf-8")
            Path(os.environ["OSU_CHECKUPDATES"]).chmod(0o755)
            check_now(load(), dry_run=True)
            state = cancel()
            self.assertIn("Cancelled", state["detail"])

    def test_scheduled_unknown_metered_retries(self) -> None:
        with TempHome():
            os.environ["OSU_METERED"] = "maybe"
            state = tick(load(), scheduled=True, dry_run=True)
            self.assertTrue(state["retry_needed"])
            self.assertEqual(state["label"], "Waiting")

    def test_stopped_install_clears_an_earlier_retry(self) -> None:
        with TempHome() as env:
            checker = env.root / "checkupdates"
            checker.write_text("#!/bin/sh\necho 'foo 1 -> 2'\n", encoding="utf-8")
            checker.chmod(0o755)
            os.environ["OSU_CHECKUPDATES"] = str(checker)
            ready = check_now(load(), dry_run=True)
            self.assertEqual(ready["phase"], "ready")
            from osu.state import load_state, save_state

            waiting = load_state()
            waiting["retry_needed"] = True
            save_state(waiting)
            cfg = load()
            cfg["backup"]["require_snapshot"] = True
            cfg["wait"]["enabled"] = False
            # The stop must come from missing snapshot support, not from the
            # host. Hide snapper so a machine that has it still takes this path.
            real_which = snapshot.which
            with mock.patch(
                "osu.snapshot.which",
                side_effect=lambda name: None if name == "snapper" else real_which(name),
            ):
                state = approve(cfg, assume_yes=True, dry_run=True)
            self.assertEqual(state["label"], "Stopped")
            self.assertEqual(state["phase"], "failed")
            self.assertIn("Snapper is not installed", state["detail"])
            self.assertFalse(state["retry_needed"])

    def test_expired_pause_restores_a_pending_retry(self) -> None:
        with TempHome():
            from datetime import timedelta
            from osu.state import iso, load_state, save_state, utcnow

            state = load_state()
            state.update(
                {
                    "phase": "paused",
                    "paused_until": iso(utcnow() - timedelta(minutes=1)),
                    "retry_needed": True,
                    "checked": True,
                }
            )
            save_state(state)
            resumed = tick(load(), retry=True, dry_run=True)
            self.assertNotEqual(resumed.get("phase"), "paused")
            self.assertNotEqual(resumed.get("label"), "Paused")

    def test_notify_detail_is_a_clean_sentence(self) -> None:
        with TempHome() as env:
            checker = env.root / "checkupdates"
            checker.write_text("#!/bin/sh\necho 'foo 1 -> 2'\n", encoding="utf-8")
            checker.chmod(0o755)
            os.environ["OSU_CHECKUPDATES"] = str(checker)
            from osu.flow import _held_note

            self.assertEqual(_held_note(1, "plugin"), "1 plugin update is available and stays notify-only.")
            self.assertEqual(_held_note(2, "plugin"), "2 plugin updates are available and stay notify-only.")
            self.assertEqual(_held_note(1, "theme"), "1 theme update is available and stays notify-only.")
            self.assertEqual(_held_note(2, "theme"), "2 theme updates are available and stay notify-only.")
            state = check_now(load(), dry_run=True)
            self.assertIn("Notify-only is on.", state["detail"])
            self.assertNotIn("(notify only)", state["detail"])
            self.assertTrue(state["detail"].endswith("."))

    def test_notify_check_does_not_leave_a_retry_pending(self) -> None:
        with TempHome() as env:
            checker = env.root / "checkupdates"
            checker.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
            checker.chmod(0o755)
            os.environ["OSU_CHECKUPDATES"] = str(checker)
            state = check_now(load(), dry_run=True)
            self.assertFalse(state["retry_needed"])
            idle = tick(load(), retry=True, dry_run=True)
            self.assertFalse(idle.get("retry_needed"))

    def test_helper_status_does_not_print_override_path(self) -> None:
        with TempHome() as env:
            helper = env.root / "secret-helper-path"
            helper.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
            helper.chmod(0o755)
            from io import StringIO
            from unittest.mock import patch

            buf = StringIO()
            with patch("sys.stdout", buf), patch("osu.helper.trusted_helper", return_value=helper):
                self.assertEqual(main(["helper", "status"]), 0)
            self.assertIn("installed", buf.getvalue())
            self.assertNotIn(str(helper), buf.getvalue())

    def test_mise_up_to_date_is_not_a_pending_update(self) -> None:
        with TempHome() as env:
            script = env.root / "mise"
            script.write_text("#!/bin/sh\necho 'All tools are up to date'\n", encoding="utf-8")
            script.chmod(0o755)
            os.environ["OSU_MISE_CHECK"] = str(script)
            self.assertEqual(check_mise(), [])

    def test_firmware_only_is_a_notice_not_an_install(self) -> None:
        with TempHome() as env:
            os.environ["OSU_CHECKUPDATES"] = str(env.root / "checkupdates")
            Path(os.environ["OSU_CHECKUPDATES"]).write_text("#!/bin/sh\nexit 2\n", encoding="utf-8")
            Path(os.environ["OSU_CHECKUPDATES"]).chmod(0o755)
            os.environ["OSU_FIRMWARE_CHECK"] = str(env.root / "firmware")
            Path(os.environ["OSU_FIRMWARE_CHECK"]).write_text(
                "#!/bin/sh\necho '{\"Devices\":[{\"Name\":\"SSD\"}]}'\n",
                encoding="utf-8",
            )
            Path(os.environ["OSU_FIRMWARE_CHECK"]).chmod(0o755)
            cfg = load()
            cfg["categories"]["firmware"] = True
            state = check_now(cfg, dry_run=True)
            self.assertEqual(state["pending_count"], 0)
            self.assertEqual(state["phase"], "idle")
            self.assertIn("firmware", state["detail"].lower())
            self.assertIn("omarchy update firmware", state["detail"])

    def test_stale_cancel_flag_does_not_block_later_install(self) -> None:
        with TempHome() as env:
            from osu.paths import cancel_flag

            cancel_flag().parent.mkdir(parents=True, exist_ok=True)
            cancel_flag().write_text("1\n", encoding="utf-8")
            cancel()
            self.assertFalse(cancel_flag().exists())
            mock = env.root / "omarchy-update"
            log = env.root / "update.log"
            mock.write_text(f"#!/bin/sh\necho ran > {log}\n", encoding="utf-8")
            mock.chmod(0o755)
            env.omarchy_update = mock
            os.environ["OSU_CHECKUPDATES"] = str(env.root / "checkupdates")
            Path(os.environ["OSU_CHECKUPDATES"]).write_text("#!/bin/sh\necho 'foo 1 -> 2'\n", encoding="utf-8")
            Path(os.environ["OSU_CHECKUPDATES"]).chmod(0o755)
            cfg = load()
            cfg["backup"]["require_snapshot"] = False
            cfg["health"]["network"] = False
            cfg["health"]["display"] = False
            cfg["health"]["shell"] = False
            cfg["health"]["retry_seconds"] = 0
            cfg["wait"]["enabled"] = False
            check_now(cfg, dry_run=True)
            state = approve(cfg, assume_yes=True, dry_run=False)
            self.assertTrue(log.exists())
            self.assertEqual(state["last_result"], "ok")

    def test_later_approval_works_after_an_earlier_cancel(self) -> None:
        with TempHome() as env:
            mock = env.root / "omarchy-update"
            log = env.root / "update.log"
            mock.write_text(f"#!/bin/sh\necho ran > {log}\n", encoding="utf-8")
            mock.chmod(0o755)
            env.omarchy_update = mock
            os.environ["OSU_CHECKUPDATES"] = str(env.root / "checkupdates")
            Path(os.environ["OSU_CHECKUPDATES"]).write_text("#!/bin/sh\necho 'foo 1 -> 2'\n", encoding="utf-8")
            Path(os.environ["OSU_CHECKUPDATES"]).chmod(0o755)
            cfg = load()
            cfg["backup"]["require_snapshot"] = False
            cfg["health"]["network"] = False
            cfg["health"]["display"] = False
            cfg["health"]["shell"] = False
            cfg["health"]["retry_seconds"] = 0
            cfg["wait"]["enabled"] = False
            check_now(cfg, dry_run=True)
            cancel()
            state = approve(cfg, assume_yes=True, dry_run=False)
            self.assertTrue(log.exists())
            self.assertEqual(state["last_result"], "ok")

    def test_approval_refuses_a_list_that_changed_during_prompt(self) -> None:
        with TempHome() as env:
            mock = env.root / "omarchy-update"
            log = env.root / "update.log"
            mock.write_text(f"#!/bin/sh\necho ran > {log}\n", encoding="utf-8")
            mock.chmod(0o755)
            env.omarchy_update = mock
            script = env.root / "checkupdates"
            script.write_text("#!/bin/sh\necho 'foo 1 -> 2'\n", encoding="utf-8")
            script.chmod(0o755)
            os.environ["OSU_CHECKUPDATES"] = str(script)
            cfg = load()
            cfg["backup"]["require_snapshot"] = False
            cfg["health"]["network"] = False
            cfg["health"]["display"] = False
            cfg["health"]["shell"] = False
            cfg["health"]["retry_seconds"] = 0
            cfg["wait"]["enabled"] = False
            check_now(cfg, dry_run=True)

            def confirmer(_text: str) -> bool:
                script.write_text("#!/bin/sh\necho 'bar 1 -> 2'\n", encoding="utf-8")
                check_now(cfg, dry_run=True)
                return True

            state = approve(cfg, assume_yes=False, dry_run=False, confirmer=confirmer)
            self.assertFalse(log.exists())
            self.assertNotEqual(state.get("last_result"), "ok")

    def test_restore_writes_children_before_locking_directory_mode(self) -> None:
        with TempHome() as env:
            config = xdg_config_home()
            locked = config / "locked-app"
            locked.mkdir(parents=True)
            (locked / "note.txt").write_text("kept\n", encoding="utf-8")
            os.chmod(locked, 0o555)
            create_backup()
            os.chmod(locked, 0o700)
            (locked / "note.txt").unlink()
            restore_config(sorted((env.home / ".local/state/omarchy-safe-update/backups").glob("*.tar.gz"))[-1])
            self.assertEqual((locked / "note.txt").read_text(encoding="utf-8"), "kept\n")
            self.assertEqual(locked.stat().st_mode & 0o777, 0o555)
            os.chmod(locked, 0o700)

    def test_cancel_during_approval_prompt_stops_install(self) -> None:
        with TempHome() as env:
            mock = env.root / "omarchy-update"
            log = env.root / "update.log"
            mock.write_text(f"#!/bin/sh\necho ran > {log}\n", encoding="utf-8")
            mock.chmod(0o755)
            env.omarchy_update = mock
            os.environ["OSU_CHECKUPDATES"] = str(env.root / "checkupdates")
            Path(os.environ["OSU_CHECKUPDATES"]).write_text("#!/bin/sh\necho 'foo 1 -> 2'\n", encoding="utf-8")
            Path(os.environ["OSU_CHECKUPDATES"]).chmod(0o755)
            cfg = load()
            cfg["backup"]["require_snapshot"] = False
            cfg["health"]["network"] = False
            cfg["health"]["display"] = False
            cfg["health"]["shell"] = False
            cfg["health"]["retry_seconds"] = 0
            cfg["wait"]["enabled"] = False
            check_now(cfg, dry_run=True)

            def confirmer(_text: str) -> bool:
                cancel()
                return True

            state = approve(cfg, assume_yes=False, dry_run=False, confirmer=confirmer)
            self.assertFalse(log.exists())
            self.assertIn("Cancelled", state.get("detail", ""))

    def test_category_failure_still_runs_health_checks(self) -> None:
        from unittest.mock import patch

        with TempHome() as env:
            bindir = env.root / "bin"
            bindir.mkdir()
            omarchy = bindir / "omarchy"
            omarchy.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
            omarchy.chmod(0o755)
            flatpak = bindir / "flatpak"
            flatpak.write_text("#!/bin/sh\nexit 1\n", encoding="utf-8")
            flatpak.chmod(0o755)
            os.environ["PATH"] = f"{bindir}:{os.environ.get('PATH', '')}"
            os.environ["OSU_CHECKUPDATES"] = str(env.root / "checkupdates")
            Path(os.environ["OSU_CHECKUPDATES"]).write_text("#!/bin/sh\necho 'foo 1 -> 2'\n", encoding="utf-8")
            Path(os.environ["OSU_CHECKUPDATES"]).chmod(0o755)
            cfg = load()
            cfg["backup"]["require_snapshot"] = False
            cfg["categories"]["flatpak"] = True
            cfg["categories"]["snap"] = False
            cfg["categories"]["plugins"] = False
            cfg["categories"]["themes"] = False
            cfg["health"]["network"] = False
            cfg["health"]["display"] = False
            cfg["health"]["shell"] = False
            cfg["health"]["retry_seconds"] = 0
            cfg["wait"]["enabled"] = False
            check_now(cfg, dry_run=True)
            called = {"health": False}

            def fake_health(*_args, **_kwargs):
                called["health"] = True
                return [{"name": "network", "ok": True, "detail": "ok"}]

            with patch("osu.flow.health.run_checks", side_effect=fake_health):
                state = approve(cfg, assume_yes=True, dry_run=False)
            self.assertTrue(called["health"])
            self.assertEqual(state["phase"], "failed")
            self.assertIn("flatpak update", state["detail"])
            self.assertIn("Rollback", state["detail"])

    def test_stale_category_error_does_not_hide_later_failure(self) -> None:
        with TempHome() as env:
            mock = env.root / "omarchy-update"
            mock.write_text("#!/bin/sh\nexit 7\n", encoding="utf-8")
            mock.chmod(0o755)
            env.omarchy_update = mock
            os.environ["OSU_CHECKUPDATES"] = str(env.root / "checkupdates")
            Path(os.environ["OSU_CHECKUPDATES"]).write_text("#!/bin/sh\necho 'foo 1 -> 2'\n", encoding="utf-8")
            Path(os.environ["OSU_CHECKUPDATES"]).chmod(0o755)
            cfg = load()
            cfg["backup"]["require_snapshot"] = False
            cfg["health"]["network"] = False
            cfg["health"]["display"] = False
            cfg["health"]["shell"] = False
            cfg["health"]["retry_seconds"] = 0
            cfg["wait"]["enabled"] = False
            check_now(cfg, dry_run=True)
            state = load_state()
            state["category_error"] = "flatpak update -y exited with status 1."
            from osu.state import save_state

            save_state(state)
            state = approve(cfg, assume_yes=True, dry_run=False)
            self.assertIn("status 7", state["detail"])
            self.assertNotIn("flatpak", state["detail"])

    def test_restore_keeps_private_directory_modes(self) -> None:
        with TempHome() as env:
            config = xdg_config_home()
            private = config / "private-app"
            private.mkdir(parents=True)
            (private / "secret.txt").write_text("secret\n", encoding="utf-8")
            os.chmod(private, 0o700)
            os.chmod(private / "secret.txt", 0o600)
            old_umask = os.umask(0o022)
            try:
                create_backup()
            finally:
                os.umask(old_umask)
            os.chmod(private, 0o755)
            old_umask = os.umask(0o022)
            try:
                restore_config(sorted((env.home / ".local/state/omarchy-safe-update/backups").glob("*.tar.gz"))[-1])
            finally:
                os.umask(old_umask)
            self.assertEqual(private.stat().st_mode & 0o777, 0o700)
            self.assertEqual((private / "secret.txt").stat().st_mode & 0o777, 0o600)

    def test_category_update_failure_is_reported(self) -> None:
        from osu.flow import _run_separate_category_updates
        from unittest.mock import patch

        cfg = load()
        cfg["categories"]["flatpak"] = True
        cfg["categories"]["snap"] = False
        cfg["categories"]["plugins"] = False
        cfg["categories"]["themes"] = False
        with patch("osu.flow.which", side_effect=lambda name: "/usr/bin/flatpak" if name == "flatpak" else None):
            with patch("osu.flow.run_passthrough", return_value=1):
                ok, detail = _run_separate_category_updates(cfg, dry_run=False)
        self.assertFalse(ok)
        self.assertIn("flatpak update", detail)

    def test_restore_does_not_follow_or_wipe_config_symlinks(self) -> None:
        with TempHome() as env:
            config = xdg_config_home()
            config.mkdir(parents=True, exist_ok=True)
            outside = env.root / "outside.txt"
            outside.write_text("keep\n", encoding="utf-8")
            (config / "marker.txt").write_text("before\n", encoding="utf-8")
            folder = config / "app"
            folder.mkdir()
            (folder / "saved.txt").write_text("saved\n", encoding="utf-8")
            create_backup()
            (config / "marker.txt").unlink()
            (config / "marker.txt").symlink_to(outside)
            (folder / "extra.txt").write_text("extra\n", encoding="utf-8")
            restore_config(sorted((env.home / ".local/state/omarchy-safe-update/backups").glob("*.tar.gz"))[-1])
            self.assertEqual((config / "marker.txt").read_text(encoding="utf-8"), "before\n")
            self.assertFalse((config / "marker.txt").is_symlink())
            self.assertEqual(outside.read_text(encoding="utf-8"), "keep\n")
            self.assertEqual((folder / "extra.txt").read_text(encoding="utf-8"), "extra\n")

    def test_rejected_pause_cli_fails(self) -> None:
        with TempHome():
            self.assertEqual(main(["pause", "2d"]), 1)
            self.assertNotEqual(load_state().get("phase"), "paused")

    def test_restore_writes_dot_config(self) -> None:
        with TempHome() as env:
            config = xdg_config_home()
            config.mkdir(parents=True, exist_ok=True)
            (config / "marker.txt").write_text("before\n", encoding="utf-8")
            create_backup()
            (config / "marker.txt").write_text("after\n", encoding="utf-8")
            restore_config(sorted((env.home / ".local/state/omarchy-safe-update/backups").glob("*.tar.gz"))[-1])
            self.assertEqual((config / "marker.txt").read_text(encoding="utf-8"), "before\n")
            self.assertFalse((env.home / "config").exists())

    def test_manual_check_keeps_pause(self) -> None:
        with TempHome():
            pause("")
            state = check_now(load(), dry_run=True)
            self.assertEqual(state["phase"], "paused")

    def test_unknown_pause_is_rejected(self) -> None:
        with TempHome():
            state = pause("2d")
            self.assertNotEqual(state.get("phase"), "paused")

    def test_cli_dry_run_and_status(self) -> None:
        with TempHome() as env:
            os.environ["OSU_CHECKUPDATES"] = str(env.root / "checkupdates")
            Path(os.environ["OSU_CHECKUPDATES"]).write_text("#!/bin/sh\nexit 2\n", encoding="utf-8")
            Path(os.environ["OSU_CHECKUPDATES"]).chmod(0o755)
            self.assertEqual(main(["status"]), 0)
            self.assertEqual(main(["check", "--dry-run"]), 0)
            state = load_state()
            self.assertTrue(state["checked"])


if __name__ == "__main__":
    unittest.main()
