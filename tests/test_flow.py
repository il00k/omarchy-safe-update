from __future__ import annotations

import os
import stat
import sys
import unittest
from pathlib import Path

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
from osu.runner import Result
from osu.state import load_state


def fake_runner(mapping):
    def runner(argv, timeout=60, **kwargs):
        key = argv[0]
        if key in mapping:
            code, out, err = mapping[key]
            return Result(list(argv), code, out, err)
        if argv[:2] == ["sudo", "-n"]:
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
            os.environ["OSU_DOWNLOAD"] = str(env.root / "download")
            Path(os.environ["OSU_DOWNLOAD"]).write_text(f"#!/bin/sh\ntouch {called}\n", encoding="utf-8")
            Path(os.environ["OSU_DOWNLOAD"]).chmod(0o755)
            cfg = load()
            self.assertEqual(cfg["mode"], "notify")
            check_now(cfg, dry_run=False)
            self.assertFalse(called.exists())

    def test_download_uses_sudo_n_and_fails_cleanly(self) -> None:
        with TempHome() as env:
            helper = env.root / "helper"
            helper.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
            helper.chmod(0o755)
            os.environ["OSU_DOWNLOAD_HELPER"] = str(helper)
            from osu.download import download_system

            ok, detail = download_system(["foo 1 -> 2"], runner=fake_runner({}), dry_run=False)
            self.assertFalse(ok)
            self.assertIn("sudo -n", detail)

    def test_approve_runs_mocked_omarchy_update(self) -> None:
        with TempHome() as env:
            mock = env.root / "omarchy-update"
            log = env.root / "update.log"
            mock.write_text(f"#!/bin/sh\necho ran > {log}\n", encoding="utf-8")
            mock.chmod(0o755)
            os.environ["OSU_OMARCHY_UPDATE"] = str(mock)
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

    def test_helper_status_does_not_print_override_path(self) -> None:
        with TempHome() as env:
            helper = env.root / "secret-helper-path"
            helper.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
            helper.chmod(0o755)
            os.environ["OSU_DOWNLOAD_HELPER"] = str(helper)
            from io import StringIO
            from unittest.mock import patch

            buf = StringIO()
            with patch("sys.stdout", buf):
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
