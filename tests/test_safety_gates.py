from __future__ import annotations

import io
import json
import os
import platform
import re
import shlex
import stat
import subprocess
import tarfile
import sys
import unittest
from contextlib import redirect_stdout
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "lib"))
sys.path.insert(0, str(ROOT / "tests"))

from helpers import TempHome
from osu import backup, config, flow, health, helper, news, preflight, progress, recovery, snapshot, state, timer
from osu.cli import main
from osu.config import load
from osu.flow import acknowledge_news, approve, check_now, recover, tick
from osu.risk import classify, parse_pending
from osu.runner import Result, run
from osu.state import exclusive_lock, iso, load_state, public_status, save_state

NOW = datetime(2026, 12, 30, 12, 0, tzinfo=timezone.utc)


def runner_for(responses: dict[tuple[str, ...], tuple[int, str]]):
    """Answer an argv by its longest matching prefix; anything else runs for real."""
    calls: list[list[str]] = []

    def runner(argv, timeout=60, **_kwargs):
        calls.append(list(argv))
        for size in range(len(argv), 0, -1):
            hit = responses.get(tuple(argv[:size]))
            if hit is not None:
                return Result(list(argv), hit[0], hit[1], "")
        return run(argv, timeout=timeout)

    runner.calls = calls
    return runner


PACMAN_IDLE = runner_for({("/usr/bin/pgrep", "-x", "pacman"): (1, "")})
PACMAN_BUSY = runner_for({("/usr/bin/pgrep", "-x", "pacman"): (0, "4242\n")})


def script(path: Path, body: str) -> Path:
    path.write_text("#!/bin/sh\n" + body, encoding="utf-8")
    path.chmod(0o755)
    return path


def quiet_cfg(snapshot: bool = False):
    cfg = load()
    cfg["backup"]["require_snapshot"] = snapshot
    cfg["health"].update({"network": False, "display": False, "shell": False, "audio": False, "failed_units": False})
    cfg["health"]["retry_seconds"] = 0
    cfg["wait"]["enabled"] = False
    return cfg


class Updatable:
    """A temp home with one pending package and a mocked omarchy update."""

    def __init__(self, env: TempHome, lines: str = "foo 1 -> 2") -> None:
        self.log = env.root / "update.log"
        self.checker = script(env.root / "checkupdates", "".join(f"echo '{line}'\n" for line in lines.split("\n")))
        self.update = script(env.root / "omarchy-update", f"echo ran > {self.log}\n")
        env.use_check("checkupdates", str(self.checker))
        env.omarchy_update = self.update


def silent(fn, *args, **kwargs):
    with redirect_stdout(io.StringIO()) as out:
        result = fn(*args, **kwargs)
    return result, out.getvalue()


class PendingItemsTests(unittest.TestCase):
    def test_kernel_line_parses_into_a_risky_reboot_item(self) -> None:
        item = parse_pending("linux 6.12.1-1 -> 6.12.2-1", "system")
        self.assertEqual(
            item,
            {
                "name": "linux",
                "old_version": "6.12.1-1",
                "new_version": "6.12.2-1",
                "source": "system",
                "risky": True,
                "risk_level": "high",
                "risk_reason": "kernel",
                "reboot_needed": True,
            },
        )

    def test_ordinary_package_is_low_risk_without_reboot(self) -> None:
        item = parse_pending("ripgrep 14.1.0-1 -> 14.1.1-1", "aur")
        self.assertFalse(item["risky"])
        self.assertEqual(item["risk_level"], "low")
        self.assertFalse(item["reboot_needed"])
        self.assertEqual(item["source"], "aur")

    def test_risky_names_cover_core_desktop_and_boot(self) -> None:
        for name in ("glibc", "systemd", "nvidia-open", "linux-firmware-intel", "limine", "snapper", "pacman", "amd-ucode"):
            self.assertEqual(parse_pending(f"{name} 1 -> 2", "system")["risk_level"], "high", name)
        for name in ("mesa", "hyprland", "pipewire-pulse"):
            self.assertEqual(parse_pending(f"{name} 1 -> 2", "system")["risk_level"], "medium", name)
        self.assertEqual(classify(["mesa 1 -> 2"])[0], "medium")
        self.assertEqual(classify(["foo 1 -> 2"])[0], "low")

    def test_check_stores_pending_items_and_reboot_badge(self) -> None:
        with TempHome() as env:
            Updatable(env, "linux 6.12.1-1 -> 6.12.2-1\nfoo 1 -> 2")
            state = check_now(load(), dry_run=True, runner=PACMAN_IDLE)
            names = [item["name"] for item in state["pending_items"]]
            self.assertEqual(names, ["linux", "foo"])
            self.assertTrue(state["reboot_needed"])
            status = json.loads((env.home / ".local/state/omarchy-safe-update/status.json").read_text())
            self.assertTrue(status["reboot_needed"])
            self.assertEqual(status["packages"], ["linux 6.12.1-1 -> 6.12.2-1", "foo 1 -> 2"])

    def test_check_without_risky_packages_needs_no_reboot(self) -> None:
        with TempHome() as env:
            Updatable(env, "foo 1 -> 2")
            state = check_now(load(), dry_run=True, runner=PACMAN_IDLE)
            self.assertFalse(state["reboot_needed"])
            self.assertFalse(state["pending_items"][0]["risky"])


class RecoveryTests(unittest.TestCase):
    def test_stale_lock_is_reported_with_manual_rm_step(self) -> None:
        with TempHome() as env:
            lock = env.root / "db.lck"
            lock.write_text("", encoding="utf-8")
            found = recovery.detect({"phase": "idle"}, PACMAN_IDLE)
            self.assertTrue(found["detected"])
            self.assertTrue(found["stale_lock"])
            self.assertIn(f"sudo rm -- {shlex.quote(str(lock))}", " ".join(found["steps"]))
            self.assertIn("Limine", " ".join(found["steps"]))

    def test_lock_removal_step_is_quoted_and_ends_options(self) -> None:
        with TempHome() as env:
            odd = env.root / "odd dir; rm -rf ~" / "db.lck"
            odd.parent.mkdir()
            odd.write_text("", encoding="utf-8")
            with mock.patch("osu.recovery.PACMAN_LOCK", odd):
                found = recovery.detect({"phase": "idle"}, PACMAN_IDLE)
            step = next(item for item in found["steps"] if "sudo rm" in item)
            self.assertIn("sudo rm -- '", step)
            command = step.split(": ", 1)[1]
            self.assertEqual(shlex.split(command), ["sudo", "rm", "--", str(odd)])

    def test_only_pgrep_status_1_means_pacman_is_not_running(self) -> None:
        for code in (2, 3, 124, 127, -9):
            unknown = runner_for({("/usr/bin/pgrep", "-x", "pacman"): (code, "")})
            self.assertTrue(recovery.pacman_running(unknown), code)
        self.assertFalse(recovery.pacman_running(PACMAN_IDLE))
        self.assertTrue(recovery.pacman_running(PACMAN_BUSY))

        def broken(argv, timeout=60, **_kwargs):
            raise OSError("pgrep is missing")

        self.assertTrue(recovery.pacman_running(broken))

    def test_unknown_pgrep_result_never_reports_a_stale_lock(self) -> None:
        with TempHome() as env:
            (env.root / "db.lck").write_text("", encoding="utf-8")
            for code in (124, 127, 2):
                found = recovery.detect({"phase": "idle"}, runner_for({("/usr/bin/pgrep", "-x", "pacman"): (code, "")}))
                self.assertFalse(found["stale_lock"], code)
                self.assertNotIn("sudo rm", " ".join(found["steps"]))

    def test_interrupted_preparing_phase_needs_no_pacman_recovery(self) -> None:
        with TempHome():
            state = load_state()
            state.update({"phase": "preparing", "checked": True, "packages": ["foo 1 -> 2"], "pending_count": 1})
            save_state(state)
            self.assertNotIn("preparing", recovery.UPDATE_PHASES)
            self.assertFalse(recovery.detect(load_state(), PACMAN_IDLE)["detected"])
            _state, out = silent(approve, quiet_cfg(), assume_yes=False, runner=PACMAN_IDLE, confirmer=lambda _t: False)
            after = load_state()
            self.assertEqual(after["phase"], "ready")
            self.assertNotEqual(after.get("last_result"), "interrupted")
            self.assertIn("Nothing was installed", after["detail"])
            self.assertNotIn("pacman -Dk", out)

    def test_lock_held_by_running_pacman_is_not_stale(self) -> None:
        with TempHome() as env:
            (env.root / "db.lck").write_text("", encoding="utf-8")
            found = recovery.detect({"phase": "idle"}, PACMAN_BUSY)
            self.assertFalse(found["detected"])
            self.assertTrue(found["pacman_running"])
            self.assertNotIn("sudo rm", " ".join(found["steps"]))

    def test_clean_machine_has_nothing_to_recover(self) -> None:
        with TempHome():
            found = recovery.detect({"phase": "ready"}, PACMAN_IDLE)
            self.assertFalse(found["detected"])
            self.assertEqual(found["steps"], [])

    def _stuck(self) -> None:
        state = load_state()
        state.update({"phase": "installing", "checked": True, "packages": ["foo 1 -> 2"], "pending_count": 1})
        save_state(state)

    def test_tick_reports_interrupted_update_and_skips_the_check(self) -> None:
        with TempHome() as env:
            marker = env.root / "checked"
            env.use_check("checkupdates", str(script(env.root / "checkupdates", f"touch {marker}\n")))
            self._stuck()
            state = tick(load(), dry_run=True, runner=PACMAN_IDLE)
            self.assertEqual(state["label"], "Interrupted")
            self.assertEqual(state["recovery"]["stuck_phase"], "installing")
            self.assertFalse(marker.exists())
            # The next run keeps reporting it until recover resets the state.
            again = check_now(load(), dry_run=True, runner=PACMAN_IDLE)
            self.assertEqual(again["label"], "Interrupted")
            self.assertFalse(marker.exists())

    def test_approve_refuses_after_an_interrupted_update(self) -> None:
        with TempHome() as env:
            update = Updatable(env)
            self._stuck()
            state, out = silent(approve, quiet_cfg(), assume_yes=True, runner=PACMAN_IDLE)
            self.assertFalse(update.log.exists())
            self.assertEqual(state["label"], "Interrupted")
            self.assertIn("omarchy-safe-update recover", out)

    def test_approve_refuses_with_a_stale_lock(self) -> None:
        with TempHome() as env:
            update = Updatable(env)
            check_now(load(), dry_run=True, runner=PACMAN_IDLE)
            (env.root / "db.lck").write_text("", encoding="utf-8")
            _state, out = silent(approve, quiet_cfg(), assume_yes=True, runner=PACMAN_IDLE)
            self.assertFalse(update.log.exists())
            self.assertIn("sudo rm", out)

    def test_recover_refuses_while_pacman_runs(self) -> None:
        with TempHome() as env:
            lock = env.root / "db.lck"
            lock.write_text("", encoding="utf-8")
            self._stuck()
            (code, state), out = silent(recover, runner=PACMAN_BUSY)
            self.assertEqual(code, 1)
            self.assertEqual(load_state()["phase"], "installing")
            self.assertTrue(lock.exists())
            self.assertIn("pacman is running", out)

    def test_recover_resets_state_but_never_deletes_a_stale_lock(self) -> None:
        with TempHome() as env:
            lock = env.root / "db.lck"
            lock.write_text("", encoding="utf-8")
            self._stuck()
            (code, state), out = silent(recover, runner=PACMAN_IDLE)
            self.assertEqual(code, 1)
            self.assertTrue(lock.exists())
            self.assertEqual(state["phase"], "idle")
            self.assertEqual(state["packages"], [])
            self.assertIn(f"sudo rm -- {shlex.quote(str(lock))}", out)

    def test_recover_without_lock_resets_and_succeeds(self) -> None:
        with TempHome():
            self._stuck()
            (code, state), _out = silent(recover, runner=PACMAN_IDLE)
            self.assertEqual(code, 0)
            self.assertEqual(state["label"], "Check needed")
            self.assertFalse(recovery.detect(load_state(), PACMAN_IDLE)["detected"])

    def test_recover_with_nothing_to_do(self) -> None:
        with TempHome():
            (code, _state), out = silent(recover, runner=PACMAN_IDLE)
            self.assertEqual(code, 0)
            self.assertIn("Nothing to recover", out)

    def test_status_shows_recovery_only_when_no_update_holds_the_lock(self) -> None:
        with TempHome():
            self._stuck()
            _code, out = silent(main, ["status", "--json"])
            self.assertTrue(json.loads(out)["recovery"]["detected"])
            with exclusive_lock():
                _code, out = silent(main, ["status", "--json"])
            self.assertFalse(json.loads(out)["recovery"]["detected"])


class SnapshotTests(unittest.TestCase):
    def _which(self, *present: str):
        return lambda name: f"/usr/bin/{name}" if name in present else None

    def _root_config(self, env: TempHome) -> None:
        folder = env.root / "snapper-configs"
        folder.mkdir(exist_ok=True)
        (folder / "root").write_text('SUBVOLUME="/"\n', encoding="utf-8")

    def test_omarchy_snapshot_is_advisory_only(self) -> None:
        # omarchy update continues when omarchy-snapshot create fails, so it
        # can never replace this app's own snapshot.
        with TempHome() as env:
            self._root_config(env)
            env.omarchy_update = script(env.root / "omarchy-update", "omarchy-snapshot create\n")
            with mock.patch("osu.snapshot.which", self._which("snapper", "omarchy-snapshot")):
                plan = snapshot.detect_strategy()
            self.assertEqual(plan["strategy"], "osu-managed")
            self.assertTrue(plan["ok"])
            self.assertIn("continues if it fails", plan["detail"])

    def test_missing_snapper_config_is_unavailable(self) -> None:
        with TempHome():
            with mock.patch("osu.snapshot.which", self._which("snapper", "omarchy-snapshot")):
                plan = snapshot.detect_strategy()
            self.assertEqual(plan["strategy"], "unavailable")
            self.assertFalse(plan["ok"])

    SNAP_PAC_PRE = (
        "[Trigger]\nOperation = Upgrade\nOperation = Install\nOperation = Remove\nType = Package\nTarget = *\n\n"
        "[Action]\nDescription = Performing snapper pre snapshots...\nDepends = snap-pac\n"
        "When = PreTransaction\nExec = /usr/share/libalpm/scripts/snap-pac pre\nAbortOnFail\nNeedsTargets\n"
    )

    def _hook(self, env: TempHome, body: str | None, *, folder: str = "usr-alpm-hooks", name: str = "05-snap-pac-pre.hook"):
        hooks = env.root / folder
        hooks.mkdir(exist_ok=True)
        path = hooks / name
        if body is None:
            path.symlink_to("/dev/null")
        else:
            path.write_text(body, encoding="utf-8")
        return path

    def _strategy(self) -> str:
        with mock.patch("osu.snapshot.which", self._which("snapper")):
            return snapshot.detect_strategy()["strategy"]

    def test_active_snap_pac_pre_transaction_hook_counts_as_a_snapshot(self) -> None:
        with TempHome() as env:
            self._root_config(env)
            self._hook(env, self.SNAP_PAC_PRE)
            env.omarchy_update = script(env.root / "omarchy-update", "pacman -Syu\n")
            self.assertEqual(self._strategy(), "pacman-hook")

    def test_etc_hook_of_the_same_name_overrides_the_packaged_one(self) -> None:
        with TempHome() as env:
            self._root_config(env)
            self._hook(env, "[Action]\nWhen = PostTransaction\nExec = /bin/true\n")
            self._hook(env, self.SNAP_PAC_PRE, folder="alpm-hooks")
            self.assertEqual(self._strategy(), "pacman-hook")

    def test_hooks_that_do_not_take_a_pre_snapshot_are_rejected(self) -> None:
        cases = {
            "empty file": ("", "05-snap-pac-pre.hook"),
            "no .hook suffix": (self.SNAP_PAC_PRE, "05-snap-pac-pre.hook.disabled"),
            "commented When": (self.SNAP_PAC_PRE.replace("When = PreTransaction", "# When = PreTransaction"), "05-snap-pac-pre.hook"),
            "post transaction": (self.SNAP_PAC_PRE.replace("PreTransaction", "PostTransaction"), "05-snap-pac-pre.hook"),
            "commented Exec": (self.SNAP_PAC_PRE.replace("Exec =", "#Exec ="), "05-snap-pac-pre.hook"),
            "missing AbortOnFail": (self.SNAP_PAC_PRE.replace("AbortOnFail\n", ""), "05-snap-pac-pre.hook"),
            "AbortOnFail in Trigger": (
                self.SNAP_PAC_PRE.replace("AbortOnFail\n", "").replace("Target = *\n", "Target = *\nAbortOnFail\n"),
                "05-snap-pac-pre.hook",
            ),
            "AbortOnFail with a value": (self.SNAP_PAC_PRE.replace("AbortOnFail", "AbortOnFail = no"), "05-snap-pac-pre.hook"),
            "no Trigger": (self.SNAP_PAC_PRE.split("\n\n", 1)[1], "05-snap-pac-pre.hook"),
            "Trigger on a path": (self.SNAP_PAC_PRE.replace("Type = Package", "Type = Path"), "05-snap-pac-pre.hook"),
            "Trigger without Upgrade": (self.SNAP_PAC_PRE.replace("Operation = Upgrade\n", ""), "05-snap-pac-pre.hook"),
            "Trigger on one package": (self.SNAP_PAC_PRE.replace("Target = *", "Target = linux"), "05-snap-pac-pre.hook"),
            "post-only Exec": (self.SNAP_PAC_PRE.replace("snap-pac pre", "snap-pac post"), "05-snap-pac-pre.hook"),
            "pre only in a comment": (
                self.SNAP_PAC_PRE.replace("snap-pac pre", "snap-pac post # pre"),
                "05-snap-pac-pre.hook",
            ),
            "other script named like snap-pac": (
                self.SNAP_PAC_PRE.replace("scripts/snap-pac pre", "scripts/not-snap-pac pre"),
                "05-snap-pac-pre.hook",
            ),
        }
        for label, (body, name) in cases.items():
            with self.subTest(label), TempHome() as env:
                self._root_config(env)
                self._hook(env, body, name=name)
                self.assertEqual(self._strategy(), "osu-managed")

    def test_hook_with_an_inline_comment_after_pre_still_counts(self) -> None:
        with TempHome() as env:
            self._root_config(env)
            self._hook(env, self.SNAP_PAC_PRE.replace("snap-pac pre", "snap-pac pre # snapshot first"))
            self.assertEqual(self._strategy(), "pacman-hook")

    def test_hook_masked_with_dev_null_in_etc_is_rejected(self) -> None:
        with TempHome() as env:
            self._root_config(env)
            self._hook(env, self.SNAP_PAC_PRE)
            self._hook(env, None, folder="alpm-hooks")
            self.assertEqual(self._strategy(), "osu-managed")

    def test_without_omarchy_snapshot_this_app_takes_one(self) -> None:
        with TempHome() as env:
            self._root_config(env)
            env.omarchy_update = script(env.root / "omarchy-update", "pacman -Syu\n")
            with mock.patch("osu.snapshot.which", self._which("snapper", "omarchy-snapshot")):
                self.assertEqual(snapshot.detect_strategy()["strategy"], "osu-managed")

    def test_create_argv_is_constant_sudo_snapper(self) -> None:
        argv = list(snapshot.CREATE_ARGV)
        self.assertEqual(argv[:2], ["/usr/bin/sudo", "snapper"])
        self.assertTrue(all("/" not in part for part in argv[1:]))
        self.assertIn("--print-number", argv)

    def _passthrough(self, code: int, lines: list[str]):
        def fake(argv, *, on_line=None, env=None):
            self.seen = list(argv)
            for line in lines:
                on_line(line + "\n")
            return code

        return fake

    def test_create_verifies_the_printed_snapshot_number(self) -> None:
        with mock.patch("osu.snapshot.run_passthrough", self._passthrough(0, ["[sudo] password:", "42"])):
            ok, detail = snapshot.create_snapshot()
        self.assertTrue(ok)
        self.assertIn("42", detail)
        self.assertEqual(self.seen, list(snapshot.CREATE_ARGV))

    def test_create_fails_on_exit_status_or_missing_number(self) -> None:
        with mock.patch("osu.snapshot.run_passthrough", self._passthrough(1, [])):
            self.assertFalse(snapshot.create_snapshot()[0])
        with mock.patch("osu.snapshot.run_passthrough", self._passthrough(0, ["done"])):
            self.assertFalse(snapshot.create_snapshot()[0])

    def _osu_managed(self, env: TempHome):
        self._root_config(env)
        return mock.patch("osu.snapshot.which", self._which("snapper"))

    def test_failed_snapshot_blocks_the_update(self) -> None:
        with TempHome() as env:
            update = Updatable(env)
            check_now(load(), dry_run=True, runner=PACMAN_IDLE)
            with self._osu_managed(env), mock.patch("osu.snapshot.run_passthrough", self._passthrough(1, [])):
                state, _out = silent(approve, quiet_cfg(snapshot=True), assume_yes=True, runner=PACMAN_IDLE)
            self.assertFalse(update.log.exists())
            self.assertEqual(state["phase"], "failed")
            self.assertEqual(state["label"], "Stopped")
            self.assertIn("snapshot was not taken", state["detail"])

    def test_verified_snapshot_lets_the_update_run(self) -> None:
        with TempHome() as env:
            update = Updatable(env)
            check_now(load(), dry_run=True, runner=PACMAN_IDLE)
            with self._osu_managed(env), mock.patch("osu.snapshot.run_passthrough", self._passthrough(0, ["7"])):
                state, _out = silent(approve, quiet_cfg(snapshot=True), assume_yes=True, runner=PACMAN_IDLE)
            self.assertTrue(update.log.exists())
            self.assertEqual(state["snapshot_strategy"], "osu-managed")
            self.assertEqual(state["last_result"], "ok")

    def _require_snapshot_case(self, env: TempHome, update_body: str, created):
        update = Updatable(env)
        update.update.write_text(f"#!/bin/sh\n{update_body}echo ran > {update.log}\n", encoding="utf-8")
        self._root_config(env)
        check_now(load(), dry_run=True, runner=PACMAN_IDLE)
        with mock.patch("osu.snapshot.which", self._which("snapper", "omarchy-snapshot")), mock.patch(
            "osu.snapshot.create_snapshot", created
        ):
            state, _out = silent(approve, quiet_cfg(snapshot=True), assume_yes=True, runner=PACMAN_IDLE)
        return update, state

    def test_commented_omarchy_snapshot_does_not_satisfy_require_snapshot(self) -> None:
        with TempHome() as env:
            created = mock.Mock(return_value=(False, "snapper exited with status 1; the snapshot was not taken."))
            update, state = self._require_snapshot_case(env, "# omarchy-snapshot create\n", created)
            created.assert_called_once()
            self.assertFalse(update.log.exists())
            self.assertEqual(state["label"], "Stopped")

    def test_active_omarchy_snapshot_still_runs_this_apps_snapshot(self) -> None:
        with TempHome() as env:
            created = mock.Mock(return_value=(False, "snapper exited with status 1; the snapshot was not taken."))
            update, state = self._require_snapshot_case(env, "omarchy-snapshot create || true\n", created)
            created.assert_called_once()
            self.assertFalse(update.log.exists())
            self.assertEqual(state["phase"], "failed")

    def test_masked_snap_pac_hook_does_not_satisfy_require_snapshot(self) -> None:
        with TempHome() as env:
            self._hook(env, self.SNAP_PAC_PRE)
            self._hook(env, None, folder="alpm-hooks")
            created = mock.Mock(return_value=(False, "snapper exited with status 1; the snapshot was not taken."))
            update, state = self._require_snapshot_case(env, "", created)
            created.assert_called_once()
            self.assertFalse(update.log.exists())
            self.assertEqual(state["label"], "Stopped")

    def test_verified_snap_pac_hook_update_never_calls_snapper_itself(self) -> None:
        with TempHome() as env:
            self._hook(env, self.SNAP_PAC_PRE)
            created = mock.Mock()
            update, state = self._require_snapshot_case(env, "", created)
            created.assert_not_called()
            self.assertTrue(update.log.exists())
            self.assertEqual(state["snapshot_strategy"], "pacman-hook")

    def test_phase_stays_preparing_until_the_snapshot_succeeds(self) -> None:
        with TempHome() as env:
            seen = {}

            def created():
                seen["phase"] = load_state()["phase"]
                seen["history"] = (env.home / ".local/state/omarchy-safe-update/history.jsonl").read_text()
                return True, "Took snapshot 9."

            update, state = self._require_snapshot_case(env, "", created)
            self.assertEqual(seen["phase"], "preparing")
            self.assertNotIn("install_start", seen["history"])
            self.assertTrue(update.log.exists())
            self.assertEqual(state["last_result"], "ok")

    def test_cancel_during_the_snapshot_stops_before_omarchy_update(self) -> None:
        with TempHome() as env:
            def created():
                flow.cancel()
                return True, "Took snapshot 9."

            with redirect_stdout(io.StringIO()):
                update, state = self._require_snapshot_case(env, "", created)
            self.assertFalse(update.log.exists())
            self.assertIn("Cancelled", state["detail"])

    def test_rollback_points_to_limine_and_omarchy_menu(self) -> None:
        text = snapshot.rollback_instructions()
        self.assertIn("Limine boot menu", text)
        self.assertIn("System > Snapshots", text)


FEED = """<?xml version="1.0" encoding="utf-8"?>
<rss version="2.0"><channel><title>Arch Linux: Recent news updates</title>
<item><title>grub 2:2.12 requires manual intervention</title>
<link>https://archlinux.org/news/grub-manual/</link>
<description>&lt;p&gt;Run grub-install before rebooting.&lt;/p&gt;</description>
<pubDate>Mon, 28 Dec 2026 10:00:00 +0000</pubDate>
<guid isPermaLink="false">tag:archlinux.org,2026-12-28:/news/grub-manual/</guid></item>
<item><title>New mirror policy</title>
<link>https://archlinux.org/news/mirrors/</link>
<description>Nothing to do.</description>
<pubDate>Sun, 27 Dec 2026 10:00:00 +0000</pubDate>
<guid isPermaLink="false">tag:archlinux.org,2026-12-27:/news/mirrors/</guid></item>
<item><title>Old intervention required for foo</title>
<link>https://archlinux.org/news/old/</link>
<description>Old.</description>
<pubDate>Mon, 01 Jun 2026 10:00:00 +0000</pubDate>
<guid isPermaLink="false">tag:archlinux.org,2026-06-01:/news/old/</guid></item>
</channel></rss>""".encode()

GRUB_ID = "tag:archlinux.org,2026-12-28:/news/grub-manual/"


class NewsTests(unittest.TestCase):
    def test_parse_reads_title_link_date_and_plain_summary(self) -> None:
        items = news.parse_feed(FEED)
        self.assertEqual(len(items), 3)
        self.assertEqual(items[0]["title"], "grub 2:2.12 requires manual intervention")
        self.assertEqual(items[0]["link"], "https://archlinux.org/news/grub-manual/")
        self.assertEqual(items[0]["published"], "2026-12-28T10:00:00+00:00")
        self.assertEqual(items[0]["summary"], "Run grub-install before rebooting.")
        self.assertEqual([item["manual_intervention"] for item in items], [True, False, True])

    def test_only_recent_unacknowledged_intervention_blocks(self) -> None:
        result = news.gate(last_update=None, acknowledged=set(), fetcher=lambda _url: FEED, now=NOW)
        self.assertTrue(result["arch_news_blocking"])
        self.assertFalse(result["arch_news_offline"])
        self.assertEqual([item["id"] for item in result["arch_news_items"] if item["blocking"]], [GRUB_ID])

    def test_posts_older_than_the_last_update_do_not_block(self) -> None:
        result = news.gate(
            last_update=datetime(2026, 12, 29, tzinfo=timezone.utc),
            acknowledged=set(),
            fetcher=lambda _url: FEED,
        )
        self.assertFalse(result["arch_news_blocking"])

    def test_acknowledged_post_does_not_block(self) -> None:
        result = news.gate(last_update=None, acknowledged={GRUB_ID}, fetcher=lambda _url: FEED, now=NOW)
        self.assertFalse(result["arch_news_blocking"])

    def test_offline_fails_open_with_a_warning(self) -> None:
        def offline(_url):
            raise news.FeedError("no network")

        result = news.gate(last_update=None, acknowledged=set(), fetcher=offline, now=NOW)
        self.assertTrue(result["arch_news_offline"])
        self.assertFalse(result["arch_news_blocking"])
        self.assertIn("could not be checked", result["arch_news_warning"])

    def test_feed_with_doctype_or_bad_xml_is_rejected(self) -> None:
        with self.assertRaises(news.FeedError):
            news.parse_feed(b'<!DOCTYPE x [<!ENTITY a "b">]><rss/>')
        with self.assertRaises(news.FeedError):
            news.parse_feed(b"<rss><channel>")

    def test_feed_url_must_be_https(self) -> None:
        with self.assertRaises(news.FeedError):
            news.fetch_feed("http://archlinux.org/feeds/news/")
        with self.assertRaises(news.FeedError):
            news.fetch_feed("file:///etc/passwd")

    def _news_on(self, env: TempHome, fetcher):
        env.news_fetcher = fetcher
        return mock.patch("osu.news.fetch_feed", fetcher)

    def test_blocking_news_stops_approve_until_acknowledged(self) -> None:
        with TempHome() as env:
            update = Updatable(env)
            with self._news_on(env, lambda _url: FEED), mock.patch("osu.news.datetime") as fake_dt:
                fake_dt.now.return_value = NOW
                fake_dt.fromisoformat = datetime.fromisoformat
                state = check_now(load(), dry_run=True, runner=PACMAN_IDLE)
            self.assertTrue(state["arch_news_blocking"])
            self.assertIn("ack-news", state["detail"])
            _state, out = silent(approve, quiet_cfg(), assume_yes=True, runner=PACMAN_IDLE)
            self.assertFalse(update.log.exists())
            self.assertIn("ack-news", out)
            (code, acked), _out = silent(acknowledge_news, assume_yes=True)
            self.assertEqual(code, 0)
            self.assertFalse(acked["arch_news_blocking"])
            self.assertIn(GRUB_ID, acked["arch_news_acknowledged_ids"])
            state, _out = silent(approve, quiet_cfg(), assume_yes=True, runner=PACMAN_IDLE)
            self.assertTrue(update.log.exists())

    def test_declined_acknowledgement_keeps_the_block(self) -> None:
        with TempHome():
            state = load_state()
            state["arch_news_items"] = [{"id": "x", "title": "t", "link": "", "blocking": True}]
            state["arch_news_blocking"] = True
            save_state(state)
            (code, _state), _out = silent(acknowledge_news, confirmer=lambda _text: False)
            self.assertEqual(code, 1)
            self.assertTrue(load_state()["arch_news_blocking"])

    def test_offline_news_does_not_block_approve(self) -> None:
        def offline(_url):
            raise news.FeedError("no network")

        with TempHome() as env:
            update = Updatable(env)
            with self._news_on(env, offline):
                state = check_now(load(), dry_run=True, runner=PACMAN_IDLE)
            self.assertTrue(state["arch_news_offline"])
            self.assertIn("could not be checked", state["detail"])
            status = json.loads((env.home / ".local/state/omarchy-safe-update/status.json").read_text())
            self.assertTrue(status["arch_news_offline"])
            self.assertIn("could not be checked", status["arch_news_warning"])
            _state, out = silent(approve, quiet_cfg(), assume_yes=True, runner=PACMAN_IDLE)
            warning = out.index("WARNING: Arch news could not be checked")
            self.assertLess(warning, out.index("Starting Omarchy's update"))
            self.assertTrue(update.log.exists())

    def test_control_and_bidi_characters_are_stripped(self) -> None:
        evil = FEED.replace(
            b"grub 2:2.12 requires manual intervention",
            # Raw C0 bytes are not legal XML, but escaped ones survive unescape().
            "grub&amp;#x1b;]8;;https://evil/&amp;#x07; 2:2.12 \u202erequires\u2066 manual intervention\x9b".encode(),
        )
        item = news.parse_feed(evil)[0]
        self.assertIsNone(re.search("[\x00-\x1f\x7f-\x9f\u202a-\u202e\u2066-\u2069\u200e\u200f]", item["title"]))
        self.assertTrue(item["manual_intervention"])
        self.assertEqual(news.safe_text("a\x1b[2Jb\u200fc"), "a [2Jb c")

    def test_links_must_be_https(self) -> None:
        for bad in ("http://archlinux.org/news/x/", "javascript:alert(1)", "file:///etc/passwd", "https://user@evil/"):
            feed = FEED.replace(b"https://archlinux.org/news/grub-manual/</link>", bad.encode() + b"</link>")
            self.assertEqual(news.parse_feed(feed)[0]["link"], "", bad)
        self.assertEqual(news.parse_feed(FEED)[0]["link"], "https://archlinux.org/news/grub-manual/")

    def test_printed_news_is_sanitized(self) -> None:
        with TempHome():
            state = load_state()
            state["arch_news_items"] = [
                {"id": "x", "title": "t\x1b[31m\u202eevil", "link": "http://evil/", "blocking": True}
            ]
            state["arch_news_blocking"] = True
            save_state(state)
            (_code, _state), out = silent(acknowledge_news, confirmer=lambda _text: False)
            self.assertNotIn("\x1b", out)
            self.assertNotIn("\u202e", out)
            self.assertNotIn("http://evil/", out)

    def test_utf16_feed_cannot_hide_a_doctype(self) -> None:
        payload = '<?xml version="1.0" encoding="utf-16"?><!DOCTYPE x [<!ENTITY a "b">]><rss/>'.encode("utf-16")
        with self.assertRaises(news.FeedError):
            news.parse_feed(payload)
        with self.assertRaises(news.FeedError):
            news.parse_feed("<rss><!doctype x></rss>".encode())

    def test_redirects_are_checked_before_they_are_followed(self) -> None:
        handler = news._SameHostHTTPSRedirect("archlinux.org")
        request = news.Request("https://archlinux.org/feeds/news/")
        for target in ("http://archlinux.org/feeds/news/", "https://evil.example/feeds/news/"):
            with self.assertRaises(news.FeedError):
                handler.redirect_request(request, None, 302, "Found", {}, target)
        followed = handler.redirect_request(request, None, 302, "Found", {}, "https://archlinux.org/feeds/news")
        self.assertEqual(followed.full_url, "https://archlinux.org/feeds/news")

    def test_feed_address_is_not_read_from_the_environment(self) -> None:
        seen = []
        with mock.patch.dict(os.environ, {"OSU_ARCH_NEWS_URL": "https://evil.example/", "OSU_SKIP_NEWS": "1"}):
            news.gate(last_update=None, acknowledged=set(), fetcher=lambda url: seen.append(url) or FEED, now=NOW)
        self.assertEqual(seen, [news.NEWS_URL])


class PreflightTests(unittest.TestCase):
    def _battery(self, env: TempHome, percent: int) -> None:
        ac = env.root / "power" / "AC"
        (ac / "online").write_text("0\n", encoding="utf-8")
        bat = env.root / "power" / "BAT0"
        bat.mkdir()
        (bat / "type").write_text("Battery\n", encoding="utf-8")
        (bat / "status").write_text("Discharging\n", encoding="utf-8")
        (bat / "capacity").write_text(f"{percent}\n", encoding="utf-8")

    def _named(self, results, name):
        return next(item for item in results if item["name"] == name)

    def test_all_checks_pass_on_a_healthy_machine(self) -> None:
        with TempHome():
            results = preflight.run_preflight(load(), ["foo 1 -> 2"], runner=PACMAN_IDLE)
            self.assertEqual([item["name"] for item in results], ["power", "disk", "pacman_lock", "keyring"])
            self.assertEqual(preflight.blocking_reasons(results), [])

    def test_low_battery_blocks_and_charged_battery_passes(self) -> None:
        with TempHome() as env:
            self._battery(env, 20)
            power = self._named(preflight.run_preflight(load(), [], runner=PACMAN_IDLE), "power")
            self.assertTrue(power["blocking"])
            (env.root / "power" / "BAT0" / "capacity").write_text("80\n", encoding="utf-8")
            power = self._named(preflight.run_preflight(load(), [], runner=PACMAN_IDLE), "power")
            self.assertTrue(power["ok"])

    def test_configured_battery_threshold_is_used(self) -> None:
        with TempHome() as env:
            self._battery(env, 40)
            cfg = load()
            cfg["wait"]["min_battery_percent"] = 50
            self.assertTrue(self._named(preflight.run_preflight(cfg, [], runner=PACMAN_IDLE), "power")["blocking"])

    def test_low_disk_blocks(self) -> None:
        with TempHome():
            with mock.patch("osu.conditions.disk_free_gb", return_value=2.0):
                disk = self._named(preflight.run_preflight(load(), [], runner=PACMAN_IDLE), "disk")
            self.assertTrue(disk["blocking"])
            self.assertIn("2.0 GB", disk["detail"])

    def test_pacman_lock_blocks_whether_stale_or_busy(self) -> None:
        with TempHome() as env:
            (env.root / "db.lck").write_text("", encoding="utf-8")
            stale = self._named(preflight.run_preflight(load(), [], runner=PACMAN_IDLE), "pacman_lock")
            busy = self._named(preflight.run_preflight(load(), [], runner=PACMAN_BUSY), "pacman_lock")
            self.assertTrue(stale["blocking"] and busy["blocking"])
            self.assertIn("stale", stale["detail"])
            self.assertIn("running", busy["detail"])
            self.assertTrue((env.root / "db.lck").exists())

    def test_keyring_rides_the_full_upgrade(self) -> None:
        with TempHome() as env:
            env.omarchy_update = script(env.root / "u", "pacman -Syu\n# omarchy-update-keyring\n")
            keyring = preflight.check_keyring(["archlinux-keyring 1 -> 2"])
            self.assertTrue(keyring["ok"])
            self.assertIn("same full upgrade", keyring["detail"])
            env.omarchy_update = script(env.root / "u", "omarchy-update-keyring\n")
            self.assertIn("omarchy update refreshes", preflight.check_keyring([])["detail"])

    def test_blocking_preflight_stops_install_and_download(self) -> None:
        with TempHome() as env:
            update = Updatable(env)
            downloaded = env.root / "downloaded"
            env.download_cmd = script(env.root / "download", f"touch {downloaded}\n")
            cfg = load()
            cfg["mode"] = "download"
            with mock.patch("osu.conditions.disk_free_gb", return_value=1.0):
                state = check_now(cfg, dry_run=False, runner=PACMAN_IDLE)
                self.assertFalse(downloaded.exists())
                self.assertFalse(state["preflight_ok"])
                self.assertIn("Download waiting", state["detail"])
                state, _out = silent(approve, quiet_cfg(), assume_yes=True, runner=PACMAN_IDLE)
            self.assertFalse(update.log.exists())
            self.assertEqual(state["phase"], "waiting")
            self.assertIn("GB free", state["detail"])
            self.assertFalse(public_status(state)["preflight_ok"])

    def test_no_partial_upgrade_or_shell_strings_in_code(self) -> None:
        tracked = subprocess.run(
            ["git", "-C", str(ROOT), "ls-files", "lib", "helpers", "bin", "install.sh"],
            capture_output=True,
            text=True,
            check=True,
        ).stdout.split()
        partial = re.compile(r"(?<![\w-])-S[a-tv-zA-Z]*y[a-tv-zA-Z]*(?![\w-])")
        for name in tracked:
            text = (ROOT / name).read_text(encoding="utf-8", errors="replace")
            self.assertIsNone(partial.search(text), f"{name} has a -Sy without -u")
            if name.endswith(".py"):
                self.assertNotIn("shell=True", text, name)
                self.assertNotIn("os.system(", text, name)


class HealthTests(unittest.TestCase):
    FAILED = "● bluetooth.service loaded failed failed Bluetooth service\n"

    def test_new_failed_unit_fails_and_old_one_does_not(self) -> None:
        runner = runner_for({("systemctl", "--failed"): (0, self.FAILED), ("systemctl", "--user", "--failed"): (0, "")})
        ok, _detail, units = health.check_failed_units([], runner)
        self.assertFalse(ok)
        self.assertEqual(units, ["bluetooth.service"])
        ok, detail, _units = health.check_failed_units(["bluetooth.service"], runner)
        self.assertTrue(ok)
        self.assertIn("already failed", detail)

    def test_user_units_are_reported_too(self) -> None:
        # Both queries are mocked so the host's own failed units never leak in.
        runner = runner_for(
            {
                ("systemctl", "--failed"): (0, ""),
                ("systemctl", "--user", "--failed"): (0, "waybar.service loaded failed failed bar\n"),
            }
        )
        self.assertEqual(health.failed_units(runner), ["user:waybar.service"])

    def test_audio_up_and_down(self) -> None:
        up = runner_for({("systemctl", "--user", "is-active"): (0, "active\n")})
        self.assertTrue(health.check_audio(up)[0])
        down = runner_for({("systemctl", "--user", "is-active"): (3, "inactive\n")})
        with mock.patch("osu.health.which", return_value=None):
            self.assertFalse(health.check_audio(down)[0])

    def test_pacnew_scan_finds_files_and_skips_unreadable_folders(self) -> None:
        with TempHome() as env:
            etc = env.root / "etc"
            (etc / "pacman.conf.pacnew").write_text("", encoding="utf-8")
            (etc / "ssh").mkdir()
            (etc / "ssh" / "sshd_config.pacsave").write_text("", encoding="utf-8")
            locked = etc / "private"
            locked.mkdir()
            (locked / "secret.pacnew").write_text("", encoding="utf-8")
            locked.chmod(0)
            try:
                found = health.pacnew_files()
            finally:
                locked.chmod(0o700)
            self.assertIn(str(etc / "pacman.conf.pacnew"), found)
            self.assertIn(str(etc / "ssh" / "sshd_config.pacsave"), found)
            if os.geteuid() != 0:
                self.assertNotIn(str(locked / "secret.pacnew"), found)

    def test_reboot_needed_from_removed_kernel_or_core_packages(self) -> None:
        with TempHome() as env:
            self.assertEqual(health.reboot_needed(["foo 1 -> 2"])[0], False)
            self.assertTrue(health.reboot_needed(["glibc 1 -> 2"])[0])
            (env.root / "modules" / platform.release()).rmdir()
            reboot, detail = health.reboot_needed([])
            self.assertTrue(reboot)
            self.assertIn("no longer installed", detail)

    def test_failed_health_after_update_points_to_limine_rollback(self) -> None:
        with TempHome() as env:
            Updatable(env, "linux 1 -> 2")
            (env.root / "etc" / "mkinitcpio.conf.pacnew").write_text("", encoding="utf-8")
            check_now(load(), dry_run=True, runner=PACMAN_IDLE)
            cfg = quiet_cfg()
            cfg["health"]["failed_units"] = True
            calls = {"n": 0}
            failed_after = runner_for({("systemctl", "--failed"): (0, self.FAILED), ("systemctl", "--user", "--failed"): (0, "")})
            clean = runner_for({("/usr/bin/pgrep", "-x", "pacman"): (1, ""), ("systemctl", "--user", "--failed"): (0, "")})

            def runner(argv, timeout=60, **kwargs):
                # The baseline runs before the update, health after it.
                if argv[:2] == ["systemctl", "--failed"]:
                    calls["n"] += 1
                    return (clean if calls["n"] == 1 else failed_after)(argv, timeout)
                return clean(argv, timeout)

            state, out = silent(approve, cfg, assume_yes=True, runner=runner)
            self.assertEqual(state["label"], "Needs attention")
            # Snapshots are off here, so no snapshot rollback may be claimed.
            self.assertFalse(state["snapshot_taken"])
            self.assertIn("No pre-update snapshot was taken", state["detail"])
            self.assertNotIn("Limine boot menu", state["detail"])
            self.assertNotIn("Limine boot menu", out)
            self.assertEqual(state["failed_units"], ["bluetooth.service"])
            self.assertTrue(state["reboot_needed"])
            self.assertEqual(state["pacnew_files"], [str(env.root / "etc" / "mkinitcpio.conf.pacnew")])
            self.assertNotIn("new .pacnew", state["detail"])  # it was there before the update
            self.assertTrue(state["last_update_at"])
            self.assertTrue(any(item["name"] == "failed_units" for item in state["health_results"]))

    def test_passing_health_reports_new_pacnew_and_restart(self) -> None:
        with TempHome() as env:
            update = Updatable(env, "linux 1 -> 2")
            update.update.write_text(
                f"#!/bin/sh\necho ran > {update.log}\ntouch {env.root / 'etc' / 'pacman.conf.pacnew'}\n",
                encoding="utf-8",
            )
            check_now(load(), dry_run=True, runner=PACMAN_IDLE)
            cfg = quiet_cfg()
            state, _out = silent(approve, cfg, assume_yes=True, runner=PACMAN_IDLE)
            self.assertEqual(state["last_result"], "ok")
            self.assertTrue(state["reboot_needed"])
            self.assertIn("Restart to finish", state["detail"])
            self.assertIn("1 new .pacnew", state["detail"])
            self.assertEqual(state["pending_items"], [])


class BackgroundNeverInstallsTests(unittest.TestCase):
    def _approved_and_waiting(self, env: TempHome) -> Updatable:
        update = Updatable(env)
        check_now(load(), dry_run=True, runner=PACMAN_IDLE)
        state = load_state()
        state.update({"phase": "waiting", "approved_at": iso(), "retry_needed": True, "waiting_for": ["on battery"]})
        save_state(state)
        return update

    def test_timer_ticks_never_install_when_the_wait_clears(self) -> None:
        for kwargs in ({"retry": True}, {"scheduled": True}, {}):
            with self.subTest(**kwargs), TempHome() as env:
                update = self._approved_and_waiting(env)
                sent = []
                installer = mock.Mock(side_effect=AssertionError("background run entered _install"))
                with mock.patch("osu.flow._install", installer), mock.patch(
                    "osu.flow.notify.send", side_effect=lambda *a, **k: sent.append(a) or True
                ), mock.patch("osu.snapshot.run_passthrough") as sudo:
                    state = tick(quiet_cfg(), dry_run=False, runner=PACMAN_IDLE, **kwargs)
                installer.assert_not_called()
                sudo.assert_not_called()
                self.assertFalse(update.log.exists())
                self.assertEqual(state["phase"], "ready")
                self.assertEqual(state["label"], "Ready to install")
                self.assertEqual(state["approved_at"], "")
                self.assertFalse(state["retry_needed"])
                self.assertIn("approve again", state["detail"])
                self.assertTrue(any(args[1] == "Ready to install" for args in sent))

    def test_approval_without_a_terminal_never_installs(self) -> None:
        with TempHome() as env:
            update = Updatable(env)
            check_now(load(), dry_run=True, runner=PACMAN_IDLE)
            env.interactive = False
            with mock.patch("osu.snapshot.create_snapshot") as created:
                state, out = silent(approve, quiet_cfg(snapshot=True), assume_yes=True, runner=PACMAN_IDLE)
            created.assert_not_called()
            self.assertFalse(update.log.exists())
            self.assertEqual(state["phase"], "ready")
            self.assertIn("approval terminal", out)

    def test_interactive_terminal_needs_a_tty_on_stdin(self) -> None:
        with mock.patch("sys.stdin", io.StringIO("yes\n")):
            self.assertFalse(flow._interactive_terminal())
        with mock.patch("sys.stdin", None):
            self.assertFalse(flow._interactive_terminal())
        tty = mock.Mock()
        tty.isatty.return_value = True
        with mock.patch("sys.stdin", tty):
            self.assertTrue(flow._interactive_terminal())


class HelperTests(unittest.TestCase):
    def test_helper_path_is_never_read_from_the_environment(self) -> None:
        with TempHome() as env:
            fake = script(env.root / "helper", "exit 0\n")
            with mock.patch.dict(os.environ, {"OSU_DOWNLOAD_HELPER": str(fake)}), mock.patch(
                "osu.helper.HELPER_PATH", env.root / "missing"
            ):
                self.assertIsNone(helper.trusted_helper())

    def test_helper_not_owned_by_root_is_rejected(self) -> None:
        with TempHome() as env:
            fake = script(env.root / "helper", "exit 0\n")
            fake.chmod(0o755)
            with mock.patch("osu.helper.HELPER_PATH", fake):
                if os.geteuid() != 0:
                    self.assertIsNone(helper.trusted_helper())
                with mock.patch("osu.helper.Path.lstat") as lstat:
                    lstat.return_value = os.stat_result((stat.S_IFREG | 0o755, 0, 0, 1, 0, 0, 0, 0, 0, 0))
                    self.assertEqual(helper.trusted_helper(), fake)
                    lstat.return_value = os.stat_result((stat.S_IFREG | 0o777, 0, 0, 1, 0, 0, 0, 0, 0, 0))
                    self.assertIsNone(helper.trusted_helper())
                    lstat.return_value = os.stat_result((stat.S_IFLNK | 0o755, 0, 0, 1, 0, 0, 0, 0, 0, 0))
                    self.assertIsNone(helper.trusted_helper())

    def test_dry_run_names_absolute_sudo_and_the_constant_path(self) -> None:
        with mock.patch("osu.helper.trusted_helper", return_value=helper.HELPER_PATH):
            ok, detail = helper.download_with_helper(dry_run=True)
        self.assertTrue(ok)
        self.assertIn(f"/usr/bin/sudo -n {helper.HELPER_PATH}", detail)

    def test_no_bare_sudo_in_python_sources(self) -> None:
        for path in sorted((ROOT / "lib" / "osu").glob("*.py")):
            self.assertNotIn('["sudo"', path.read_text(encoding="utf-8"), path.name)
            self.assertNotIn('("sudo"', path.read_text(encoding="utf-8"), path.name)

    def test_root_helper_registers_cleanup_before_mktemp(self) -> None:
        text = (ROOT / "helpers" / "omarchy-safe-update-download").read_text(encoding="utf-8")
        first = text.index("$(mktemp")
        self.assertLess(text.index('dbdir=""'), first)
        self.assertLess(text.index('conf=""'), first)
        self.assertLess(text.index("trap cleanup EXIT INT TERM"), first)

    def test_root_helper_cleans_up_when_the_second_mktemp_fails(self) -> None:
        with TempHome() as env:
            bindir = env.root / "fakebin"
            bindir.mkdir()
            run_dir = env.root / "run"
            run_dir.mkdir()
            script(bindir / "id", "echo 0\n")
            # The first mktemp makes a real folder; the second one fails.
            script(
                bindir / "mktemp",
                f'if [ "$1" = "-d" ]; then d="{run_dir}/db"; /usr/bin/mkdir "$d"; echo "$d"; exit 0; fi\nexit 1\n',
            )
            text = (ROOT / "helpers" / "omarchy-safe-update-download").read_text(encoding="utf-8")
            patched = env.root / "helper.sh"
            patched.write_text(text.replace('PATH="/usr/bin:/bin"', f'PATH="{bindir}:/usr/bin:/bin"'), encoding="utf-8")
            done = subprocess.run(["/bin/sh", str(patched)], capture_output=True, text=True, check=False)
            self.assertNotEqual(done.returncode, 0)
            self.assertEqual(list(run_dir.iterdir()), [])


class HealthFailClosedTests(unittest.TestCase):
    def test_failed_units_query_error_fails_the_check(self) -> None:
        for code in (1, 4, 127):
            broken = runner_for({("systemctl", "--failed"): (code, ""), ("systemctl", "--user", "--failed"): (0, "")})
            ok, detail, units = health.check_failed_units([], broken)
            self.assertFalse(ok, code)
            self.assertIn("could not be checked", detail)
            self.assertEqual(units, [])
        user_broken = runner_for({("systemctl", "--failed"): (0, ""), ("systemctl", "--user", "--failed"): (1, "")})
        self.assertFalse(health.check_failed_units([], user_broken)[0])

        def missing(argv, timeout=60, **_kwargs):
            raise OSError("systemctl is missing")

        self.assertFalse(health.check_failed_units([], missing)[0])

    def test_url_check_refuses_invalid_redirect_targets(self) -> None:
        handler = health._CheckedRedirect()
        request = health.Request("https://example.com/")
        for target in ("file:///etc/passwd", "ftp://example.com/", "https://user:pw@example.com/", "gopher://x/"):
            with self.assertRaises(health.UnsafeRedirect):
                handler.redirect_request(request, None, 302, "Found", {}, target)
        followed = handler.redirect_request(request, None, 302, "Found", {}, "https://example.com/next")
        self.assertEqual(followed.full_url, "https://example.com/next")

    def test_url_check_reports_a_refused_redirect_as_a_failure(self) -> None:
        def opener_with_redirect(*_handlers):
            class Opener:
                def open(self, *_a, **_k):
                    raise health.UnsafeRedirect("refused redirect to an invalid URL (302)")

            return Opener()

        with mock.patch("osu.health.build_opener", opener_with_redirect):
            ok, detail = health.check_url("https://example.com/")
        self.assertFalse(ok)
        self.assertIn("refused redirect", detail)


class ConfigValidationTests(unittest.TestCase):
    def _cfg_with_delay(self, value: str):
        with TempHome() as env:
            path = env.home / ".config" / "omarchy-safe-update" / "config.toml"
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(f"[schedule]\nrandomized_delay = {json.dumps(value)}\n", encoding="utf-8")
            return load()

    def test_randomized_delay_accepts_plain_spans(self) -> None:
        for value in ("15m", "30", "1h", "2d", "45s"):
            self.assertEqual(self._cfg_with_delay(value)["schedule"]["randomized_delay"], value)

    def test_randomized_delay_rejects_directives_and_newlines(self) -> None:
        for value in ("15m\nExecStart=/bin/sh", "15m ", "1 h", "", "15min", "-5m", "15m\n"):
            with self.assertRaises(config.ConfigError, msg=repr(value)):
                self._cfg_with_delay(value)


class AtomicWriteTests(unittest.TestCase):
    def _state(self, env: TempHome) -> Path:
        folder = env.home / ".local/state/omarchy-safe-update"
        folder.mkdir(parents=True, exist_ok=True)
        return folder

    def test_history_cancel_progress_and_timer_flag_refuse_symlinks(self) -> None:
        from osu.paths import cancel_flag, history_file, progress_file, timers_disabled_flag

        with TempHome() as env:
            self._state(env)
            victim = env.root / "victim"
            victim.write_text("keep\n", encoding="utf-8")
            writers = {
                history_file: lambda: state.append_history({"event": "x"}),
                cancel_flag: flow.cancel,
                progress_file: lambda: progress.set_idle(),
                timers_disabled_flag: lambda: timer.disable_timers(),
            }
            for path_fn, write in writers.items():
                with self.subTest(path_fn.__name__):
                    target = path_fn()
                    target.unlink(missing_ok=True)
                    target.symlink_to(victim)
                    with self.assertRaises(OSError), redirect_stdout(io.StringIO()):
                        write()
                    self.assertEqual(victim.read_text(encoding="utf-8"), "keep\n")
                    target.unlink()

    def test_history_is_private_and_keeps_recent_lines(self) -> None:
        from osu.paths import history_file

        with TempHome():
            state.append_history({"event": "old", "at": "2000-01-01T00:00:00+00:00"})
            state.append_history({"event": "new"})
            path = history_file()
            self.assertEqual(stat.S_IMODE(path.stat().st_mode), 0o600)
            events = [json.loads(line)["event"] for line in path.read_text().splitlines()]
            self.assertEqual(events, ["new"])

    def test_backup_is_written_privately_and_replaces_a_symlink(self) -> None:
        with TempHome() as env:
            (env.home / ".config" / "app.conf").write_text("x", encoding="utf-8")
            from osu.paths import backup_dir

            backup_dir().mkdir(parents=True, exist_ok=True)
            victim = env.root / "victim"
            victim.write_text("keep", encoding="utf-8")
            with mock.patch("osu.backup.datetime") as fake_dt:
                fake_dt.now.return_value = NOW
                planted = backup_dir() / "config-20261230T120000Z.tar.gz"
                planted.symlink_to(victim)
                _stamp, archive = backup.create_backup()
            self.assertEqual(victim.read_text(encoding="utf-8"), "keep")
            self.assertFalse(archive.is_symlink())
            self.assertEqual(stat.S_IMODE(archive.stat().st_mode), 0o600)
            self.assertEqual([p.name for p in backup_dir().iterdir() if p.name.startswith(".")], [])

    def test_restore_skips_links_fifos_and_devices(self) -> None:
        with TempHome() as env:
            archive = env.root / "evil.tar.gz"
            with tarfile.open(archive, "w:gz") as tar:
                for name, kind in (
                    ("config", tarfile.DIRTYPE),
                    ("config/ok.conf", tarfile.REGTYPE),
                    ("config/pipe", tarfile.FIFOTYPE),
                    ("config/dev", tarfile.CHRTYPE),
                    ("config/blk", tarfile.BLKTYPE),
                    ("config/link", tarfile.SYMTYPE),
                    ("config/hard", tarfile.LNKTYPE),
                ):
                    info = tarfile.TarInfo(name)
                    info.type = kind
                    info.mode = 0o700 if kind == tarfile.DIRTYPE else 0o600
                    if kind in (tarfile.SYMTYPE, tarfile.LNKTYPE):
                        info.linkname = "config/ok.conf"
                    data = io.BytesIO(b"ok" if kind == tarfile.REGTYPE else b"")
                    info.size = 2 if kind == tarfile.REGTYPE else 0
                    tar.addfile(info, data if kind == tarfile.REGTYPE else None)
            with tarfile.open(archive, "r:gz") as tar:
                names = [member.name for member in backup._safe_members(tar, env.root / "x")]
            self.assertEqual(names, ["config", "config/ok.conf"])
            dest = env.root / "restored"
            backup.restore_config(archive, dest)
            self.assertEqual(sorted(p.name for p in dest.iterdir()), ["ok.conf"])


BAD_URLS = (
    "https://example.com:99999/",
    "https://example.com:abc/",
    "https://example.com:-1/",
    "https://exa mple.com/",
    "https://example.com/a b",
    " https://example.com/",
    "https://example.com/\r\nX-Injected: 1",
    "https://example.com/\n",
    "https://example.com/\t",
    "https://example.com/\x00",
    "https://example.com/\x1b[31m",
    "https://example.com/\x7f",
    "https://example.com/\u202e",
)


class UrlHardeningTests(unittest.TestCase):
    def test_validator_rejects_bad_ports_whitespace_and_controls_without_raising(self) -> None:
        from osu.validate import valid_http_url

        self.assertTrue(valid_http_url("https://example.com:8443/health"))
        for url in BAD_URLS:
            with self.subTest(url=url):
                self.assertFalse(valid_http_url(url))

    def test_news_links_with_bad_ports_or_controls_are_dropped(self) -> None:
        self.assertEqual(news.safe_link("https://archlinux.org/news/x/"), "https://archlinux.org/news/x/")
        from osu.validate import valid_http_url

        for url in BAD_URLS:
            # Feeds often wrap the link in whitespace; only that is trimmed.
            expected = url.strip() if url != url.strip() and valid_http_url(url.strip()) else ""
            with self.subTest(url=url):
                self.assertEqual(news.safe_link(url), expected)
        self.assertEqual(news.safe_link("\n  https://archlinux.org/news/x/\n"), "https://archlinux.org/news/x/")

    def test_config_rejects_health_urls_with_bad_ports_or_controls(self) -> None:
        with TempHome():
            for url in BAD_URLS:
                cfg = load()
                cfg["health"]["checks"] = [{"type": "url", "url": url}]
                with self.subTest(url=url), self.assertRaises(config.ConfigError):
                    config.validate(cfg)

    def test_health_check_url_refuses_bad_urls_without_a_request(self) -> None:
        with mock.patch("osu.health.build_opener", side_effect=AssertionError("no request may be made")):
            for url in BAD_URLS:
                with self.subTest(url=url):
                    self.assertEqual(health.check_url(url), (False, "invalid URL"))

    def test_health_check_url_sanitizes_the_error_text(self) -> None:
        def opener(*_handlers):
            class Opener:
                def open(self, *_a, **_k):
                    raise OSError("boom \x1b[2J\r\nfake line \u202e")

            return Opener()

        with mock.patch("osu.health.build_opener", opener):
            ok, detail = health.check_url("https://example.com/")
        self.assertFalse(ok)
        self.assertNotRegex(detail, "[\x00-\x1f\x7f\u202e]")
        self.assertIn("boom", detail)

    def test_news_redirect_pins_port_and_refuses_credentials_and_bad_urls(self) -> None:
        handler = news._SameHostHTTPSRedirect("archlinux.org")
        request = news.Request("https://archlinux.org/feeds/news/")
        for target in (
            "https://archlinux.org:8443/feeds/news/",
            "https://user@archlinux.org/feeds/news/",
            "https://user:pw@archlinux.org/feeds/news/",
            "https://archlinux.org:99999/",
            "https://archlinux.org/\r\nX: 1",
        ):
            with self.subTest(target=target), self.assertRaises(news.FeedError):
                handler.redirect_request(request, None, 302, "Found", {}, target)
        followed = handler.redirect_request(request, None, 302, "Found", {}, "https://archlinux.org:443/feeds/news")
        self.assertEqual(followed.full_url, "https://archlinux.org:443/feeds/news")
        pinned = news._SameHostHTTPSRedirect("example.com", 8443)
        with self.assertRaises(news.FeedError):
            pinned.redirect_request(news.Request("https://example.com:8443/"), None, 302, "Found", {}, "https://example.com/")


class OutputSanitizingTests(unittest.TestCase):
    HOSTILE = "evil \x1b]0;pwned\x07\x1b[2J\r\nfake \u202e"

    def _assert_clean(self, text: str) -> None:
        self.assertNotRegex(text, "[\x00-\x09\x0b-\x1f\x7f-\x9f\u202a-\u202e\u2066-\u2069]")
        self.assertNotIn("\nfake", text)

    def test_status_check_health_and_menu_strip_terminal_controls(self) -> None:
        from osu import menu

        with TempHome():
            state = load_state()
            state.update(
                {
                    "label": "Ready " + self.HOSTILE,
                    "detail": self.HOSTILE,
                    "waiting_for": [self.HOSTILE],
                    "packages": ["foo 1 -> 2 " + self.HOSTILE],
                    "categories": {"plugins": [self.HOSTILE]},
                }
            )
            save_state(state)
            for show in (lambda: main(["status"]), menu.show_status):
                out = io.StringIO()
                with redirect_stdout(out):
                    show()
                self._assert_clean(out.getvalue())
                self.assertIn("evil", out.getvalue())

            hostile_state = {"label": self.HOSTILE, "detail": self.HOSTILE, "phase": "ready"}
            out = io.StringIO()
            with mock.patch("osu.flow.check_now", return_value=hostile_state), redirect_stdout(out):
                main(["check"])
            self._assert_clean(out.getvalue())

            out = io.StringIO()
            results = [{"name": self.HOSTILE, "ok": False, "detail": self.HOSTILE}]
            with mock.patch("osu.health.run_checks", return_value=results), redirect_stdout(out):
                main(["health"])
            self._assert_clean(out.getvalue())


class LocalFileHardeningTests(unittest.TestCase):
    def test_symlinked_progress_file_is_not_read(self) -> None:
        with TempHome() as env:
            target = env.root / "elsewhere.json"
            target.write_text(json.dumps({"activity": "installing", "label": "planted"}), encoding="utf-8")
            path = progress.progress_file()
            path.parent.mkdir(parents=True, exist_ok=True)
            path.symlink_to(target)
            self.assertNotEqual(progress.load_progress().get("label"), "planted")

    def test_symlinked_lock_file_is_refused(self) -> None:
        from osu.paths import lock_file

        with TempHome() as env:
            target = env.root / "victim"
            lock = lock_file()
            lock.parent.mkdir(parents=True, exist_ok=True)
            lock.symlink_to(target)
            with self.assertRaises(OSError):
                state.lock_held()
            with self.assertRaises(OSError):
                with exclusive_lock(timeout=0):
                    pass
            self.assertFalse(target.exists())

    def test_interrupted_write_leaves_no_temp_file(self) -> None:
        from osu import atomic

        with TempHome() as env:
            folder = env.root / "out"
            folder.mkdir()
            with mock.patch("osu.atomic.os.fsync", side_effect=KeyboardInterrupt):
                with self.assertRaises(KeyboardInterrupt):
                    atomic.write_text(folder / "file.json", "{}")
            self.assertEqual(list(folder.iterdir()), [])

    def test_unit_executable_with_controls_is_never_written_into_a_unit(self) -> None:
        with TempHome():
            for bad in ("/bin/true\nExecStartPre=/bin/evil", "/bin/true\rX", "/bin/\x1btrue", "/bin/tr\x7fue"):
                with self.subTest(bad=bad), mock.patch.dict(os.environ, {"OSU_EXECUTABLE": bad}):
                    self.assertNotEqual(timer.executable(), bad)
                    units = timer.render_units(load())
                    self.assertTrue(all("ExecStartPre" not in body and "\r" not in body for body in units.values()))
            with mock.patch.dict(os.environ, {"OSU_EXECUTABLE": "/opt/osu/bin/omarchy-safe-update"}):
                self.assertIn("ExecStart=/opt/osu/bin/omarchy-safe-update tick", timer.render_units(load())[timer.SERVICE])

    def test_removed_condition_overrides_are_ignored(self) -> None:
        from osu import conditions

        with TempHome() as env:
            env.set_metered("yes")
            with mock.patch.dict(os.environ, {"OSU_METERED": "0", "OSU_NMCLI": "/bin/false"}):
                self.assertEqual(conditions.metered_state(), "yes")

    def test_uninstall_uses_absolute_sudo(self) -> None:
        text = (ROOT / "uninstall.sh").read_text(encoding="utf-8")
        for line in text.splitlines():
            code = line.split("#", 1)[0]
            for match in re.finditer(r"(\S*)sudo -n", code):
                self.assertEqual(match.group(1), "/usr/bin/", line)
        self.assertIn("/usr/bin/sudo -n", text)


class NoSafetyGateEnvOverrideTests(unittest.TestCase):
    GATE_VARS = (
        "OSU_SKIP_NEWS",
        "OSU_ARCH_NEWS_URL",
        "OSU_OMARCHY_UPDATE",
        "OSU_OMARCHY_BIN",
        "OSU_SNAPSHOT_STRATEGY",
        "OSU_SNAPPER_CONFIG_DIR",
        "OSU_ALPM_HOOK_DIRS",
        "OSU_DOWNLOAD_HELPER",
        "OSU_DOWNLOAD",
        "OSU_PACMAN_LOCK",
        "OSU_METERED",
        "OSU_NMCLI",
        "OSU_POWER_SUPPLY_DIR",
        "OSU_DISK_PATH",
        "OSU_ETC_DIR",
        "OSU_MODULES_DIR",
        "OSU_CHECKUPDATES",
        "OSU_AUR_CHECK",
        "OSU_MISE_CHECK",
        "OSU_FLATPAK_CHECK",
        "OSU_SNAP_CHECK",
        "OSU_FIRMWARE_CHECK",
        "OSU_ORPHAN_CHECK",
    )

    def test_production_code_reads_no_safety_gate_overrides(self) -> None:
        for path in sorted((ROOT / "lib" / "osu").glob("*.py")):
            text = path.read_text(encoding="utf-8")
            for name in self.GATE_VARS:
                self.assertIsNone(re.search(rf"\b{name}\b", text), f"{path.name} reads {name}")


if __name__ == "__main__":
    unittest.main()
