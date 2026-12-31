from __future__ import annotations

import fcntl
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
from osu import backup, config, flow, health, helper, news, preflight, progress, recovery, snapshot, state, timer, updatelog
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


def _history(env: TempHome) -> list[dict]:
    path = env.home / ".local/state/omarchy-safe-update/history.jsonl"
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]


def snapper_present(*names: str):
    """Make snapshot.which find only the named tools (snapper by its absolute path)."""
    found = {"snapper": snapshot.SNAPPER, "omarchy-snapshot": "/usr/bin/omarchy-snapshot"}
    allowed = {found[name] for name in names} | set(names)
    return mock.patch(
        "osu.snapshot.which",
        lambda name: name if name in allowed else None,
    )


def root_config(env: TempHome) -> None:
    folder = env.root / "snapper-configs"
    folder.mkdir(exist_ok=True)
    (folder / "root").write_text('SUBVOLUME="/"\n', encoding="utf-8")


class SnapshotTests(unittest.TestCase):
    def test_configured_snapper_means_omarchy_snapshots_first(self) -> None:
        with TempHome() as env:
            root_config(env)
            with snapper_present("snapper", "omarchy-snapshot"):
                plan = snapshot.snapshot_plan()
            self.assertEqual(plan, {"strategy": "omarchy", "configured": True, "detail": "Omarchy will snapshot first."})

    def test_each_missing_piece_is_named_with_how_to_fix_it(self) -> None:
        cases = {
            "snapper missing": (("omarchy-snapshot",), True, ["Snapper is not installed", "sudo pacman -S snapper"]),
            "root config missing": (("snapper", "omarchy-snapshot"), False, ["no 'root' config", "snapper.sh"]),
            "omarchy-snapshot missing": (("snapper",), True, ["omarchy-snapshot is not on PATH"]),
        }
        for label, (present, config, words) in cases.items():
            with self.subTest(label), TempHome() as env:
                if config:
                    root_config(env)
                with snapper_present(*present):
                    plan = snapshot.snapshot_plan()
                self.assertEqual(plan["strategy"], "unavailable")
                self.assertFalse(plan["configured"])
                self.assertTrue(plan["detail"].startswith("Snapper isn't configured"))
                self.assertIn("install/config/snapper.sh", plan["detail"])
                for word in words:
                    self.assertIn(word, plan["detail"])

    def test_this_app_never_creates_a_snapshot_or_runs_snapper_as_root(self) -> None:
        for name in ("CREATE_ARGV", "create_snapshot", "detect_strategy", "hook_dirs", "pacman_hook_takes_snapshot"):
            self.assertFalse(hasattr(snapshot, name), name)
        source = (ROOT / "lib" / "osu" / "snapshot.py").read_text(encoding="utf-8")
        # sudo appears only inside the hint text shown to the user, never in an argv.
        self.assertNotIn("/usr/bin/sudo", source)
        self.assertNotIn('"sudo"', source)
        self.assertNotIn('"create"', source)
        for path in sorted((ROOT / "lib" / "osu").glob("*.py")):
            text = path.read_text(encoding="utf-8")
            self.assertNotIn("snapper -c root create", text, path.name)
            self.assertNotIn("snap-pac.ini", text, path.name)

    def test_require_snapshot_stops_before_anything_when_snapper_is_not_set_up(self) -> None:
        with TempHome() as env:
            update = Updatable(env)
            check_now(load(), dry_run=True, runner=PACMAN_IDLE)
            with snapper_present("omarchy-snapshot"), mock.patch("osu.backup.create_backup") as backed:
                state, out = silent(approve, quiet_cfg(snapshot=True), assume_yes=True, runner=PACMAN_IDLE)
            backed.assert_not_called()
            self.assertFalse(update.log.exists())
            self.assertEqual(state["label"], "Stopped")
            self.assertFalse(state["snapshot_configured"])
            self.assertEqual(state["snapshot_strategy"], "unavailable")
            self.assertIn("Snapper isn't configured", state["detail"])
            self.assertIn("backup.require_snapshot = false", state["detail"])
            self.assertIn("Nothing was installed", state["detail"])
            self.assertIn("Snapper isn't configured", out)

    def test_without_require_snapshot_the_update_runs_with_a_warning(self) -> None:
        with TempHome() as env:
            update = Updatable(env)
            check_now(load(), dry_run=True, runner=PACMAN_IDLE)
            state, out = silent(approve, quiet_cfg(snapshot=False), assume_yes=True, runner=PACMAN_IDLE)
            self.assertTrue(update.log.exists())
            self.assertEqual(state["snapshot_strategy"], "skipped")
            self.assertFalse(state["snapshot_configured"])
            self.assertEqual(state["snapshot_status"], "not_taken")
            self.assertIn("Warning: Snapper isn't configured", out)
            self.assertEqual(state["last_result"], "ok")

    def test_configured_snapper_lets_the_update_run_and_records_the_plan(self) -> None:
        with TempHome() as env:
            update = Updatable(env)
            root_config(env)
            check_now(load(), dry_run=True, runner=PACMAN_IDLE)
            with snapper_present("snapper", "omarchy-snapshot"):
                state, out = silent(approve, quiet_cfg(snapshot=True), assume_yes=True, runner=PACMAN_IDLE)
            self.assertTrue(update.log.exists())
            self.assertEqual(state["snapshot_strategy"], "omarchy")
            self.assertTrue(state["snapshot_configured"])
            self.assertIn("Snapshot: Omarchy will snapshot first.", out)
            self.assertIn("Omarchy takes a snapshot first.", out)

    def test_a_new_snapshot_dir_is_recorded_with_its_number(self) -> None:
        with TempHome() as env:
            update = Updatable(env)
            root_config(env)
            snaps = env.root / "snapshots"
            (snaps / "4").mkdir(parents=True)
            script(update.update, f"echo 'Create system snapshot'\nmkdir {snaps / '5'}\necho ran > {update.log}\n")
            check_now(load(), dry_run=True, runner=PACMAN_IDLE)
            with snapper_present("snapper", "omarchy-snapshot"):
                state, _out = silent(approve, quiet_cfg(snapshot=True), assume_yes=True, runner=PACMAN_IDLE)
            self.assertTrue(state["snapshot_taken"])
            self.assertEqual(state["snapshot_number"], 5)
            self.assertEqual(state["snapshot_source"], "snapshots-dir")
            self.assertIn("snapshot 5", state["snapshot_detail"])
            status = public_status(load_state())
            self.assertTrue(status["snapshot_taken"])
            self.assertEqual(status["snapshot_number"], 5)
            events = [entry for entry in _history(env) if entry.get("event") == "snapshot"]
            self.assertEqual(events[-1]["number"], 5)

    def test_preflight_snapshot_row_never_blocks(self) -> None:
        with TempHome() as env:
            with snapper_present():
                row = preflight.check_snapshot(quiet_cfg(snapshot=True))
            self.assertFalse(row["ok"])
            self.assertFalse(row["blocking"])
            self.assertIn("stays stopped while backup.require_snapshot = true", row["detail"])
            root_config(env)
            with snapper_present("snapper", "omarchy-snapshot"):
                row = preflight.check_snapshot(quiet_cfg(snapshot=True))
            self.assertTrue(row["ok"])
            self.assertEqual(row["detail"], "Omarchy will snapshot first.")

    def test_newest_snapshots_reads_every_unprivileged_source(self) -> None:
        with TempHome() as env:
            snaps = env.root / "snapshots"
            for number in ("1", "7", "not-a-number"):
                (snaps / number).mkdir(parents=True)
            store = env.root / "boot-store"
            store.mkdir()
            (store / "entries").write_text(
                "omarchy\tomarchy.efi\tOmarchy\nsnapshot-6\tx@snapshot-6\tSnapshot 6\nsnapshot-3\tx\tSnapshot 3\n",
                encoding="utf-8",
            )
            snapper_list = runner_for({(snapshot.SNAPPER, "-c", "root"): (0, "number\n0\n2\n9\n")})
            with snapper_present("snapper"):
                found = snapshot.newest_snapshots(snapper_list)
            self.assertEqual(found, {"snapshots-dir": 7, "snapper": 9, "boot-entries": 6})
            denied = runner_for({(snapshot.SNAPPER, "-c", "root"): (1, "No permissions.\n")})
            (store / "entries").unlink()
            (store / "entries").symlink_to(env.root / "elsewhere")
            with snapper_present("snapper"):
                self.assertEqual(snapshot.newest_snapshots(denied), {"snapshots-dir": 7})

    def test_verify_compares_the_same_source_before_and_after(self) -> None:
        verify = snapshot.verify_taken
        taken = verify({"boot-entries": [4]}, {"boot-entries": [4, 5]}, {"snapshot_started": True})
        self.assertEqual((taken["status"], taken["number"], taken["source"]), ("taken", 5, "boot-entries"))
        # A source readable only after the update proves nothing.
        self.assertEqual(verify({}, {"snapshots-dir": [9]})["status"], "unknown")
        # snapper and /.snapshots are complete lists, so no new number means none was taken.
        self.assertEqual(verify({"snapshots-dir": [4]}, {"snapshots-dir": [4]})["status"], "not_taken")
        # Boot entries can lag, so the transcript decides.
        lagging = verify({"boot-entries": [4]}, {"boot-entries": [4]}, {"snapshot_ok": True})
        self.assertEqual((lagging["status"], lagging["number"]), ("taken", None))
        failed = verify({}, {}, {"snapshot_failed": True, "snapshot_ok": True})
        self.assertEqual(failed["status"], "not_taken")
        self.assertEqual(verify({}, {})["status"], "unknown")
        self.assertEqual(verify({}, {}, configured=False)["status"], "not_taken")
        self.assertFalse(verify({}, {})["taken"])

    def test_rollback_covers_limine_and_systemd_boot(self) -> None:
        for backend in ("limine", "systemd-boot", ""):
            with self.subTest(backend=backend):
                text = snapshot.rollback_instructions(12, backend=backend)
                self.assertIn("Limine boot menu", text)
                self.assertIn("omarchy snapshot boot 12", text)
                self.assertIn("omarchy snapshot restore 12", text)
                self.assertIn("System > Snapshots", text)
                self.assertIn("omarchy-safe-update restore-config", text)
                first = "systemd-boot" if backend == "systemd-boot" else "Limine"
                self.assertLess(text.index(first), text.index("Limine" if first == "systemd-boot" else "systemd-boot"))
        generic = snapshot.rollback_instructions(backend="limine")
        self.assertIn("omarchy snapshot boot <N>", generic)
        self.assertIn("omarchy snapshot list", generic)
        self.assertIn("omarchy snapshot boot 3", snapshot.rollback_note(3, backend="systemd-boot"))
        self.assertIn("Limine", snapshot.rollback_note(3, backend="limine"))

    def test_boot_backend_reads_omarchys_boot_state(self) -> None:
        with TempHome() as env:
            store = env.root / "boot-store"
            store.mkdir()
            (store / "state").write_text("backend=systemd-boot\nphase=active\n", encoding="utf-8")
            self.assertEqual(snapshot.boot_backend(), "systemd-boot")
            (store / "state").write_text("backend=systemd-boot\nphase=trial\n", encoding="utf-8")
            self.assertEqual(snapshot.boot_backend(), "limine")

    def test_rollback_command_uses_the_last_snapshot_number(self) -> None:
        with TempHome():
            state = load_state()
            state.update(snapshot_taken=True, snapshot_number=8)
            save_state(state)
            with mock.patch("osu.snapshot.boot_backend", return_value="systemd-boot"):
                _code, out = silent(main, ["rollback"])
            self.assertIn("omarchy snapshot boot 8", out)
            self.assertIn("omarchy snapshot restore 8", out)


class OmarchyUpdateRunTests(unittest.TestCase):
    """omarchy update -y, its exit status, and what its logs say about this run."""

    def _run(self, env: TempHome, body: str, *, lines: str = "foo 1 -> 2", pacman_log: bool = True):
        update = Updatable(env, lines)
        log = env.root / "omarchy-update.log"
        pacman = env.root / "pacman.log"
        if pacman_log:
            pacman.write_text("[2026-12-30T10:00:00-0500] [ALPM] upgraded old (1 -> 2)\n", encoding="utf-8")
        script(update.update, f"LOG={log}\nPACMAN={pacman}\necho ran > {update.log}\n{body}")
        check_now(load(), dry_run=True, runner=PACMAN_IDLE)
        state, out = silent(approve, quiet_cfg(), assume_yes=True, runner=PACMAN_IDLE)
        return update, state, out

    # Omarchy prints its package step heading before pacman changes anything.
    UPGRADED = 'echo "Update system packages"\necho "[2026-12-31T10:00:00-0500] [ALPM] upgraded foo (1 -> 2)" >> "$PACMAN"\n'

    def test_update_runs_with_dash_y_and_an_unattended_environment(self) -> None:
        self.assertEqual(flow.OMARCHY_UPDATE_ARGV, ("omarchy", "update", "-y"))
        with mock.patch.dict(
            os.environ,
            {"OMARCHY_UPDATE_LOGGED": "1", "OMARCHY_UPDATE_LOCK_FD": "9", "OMARCHY_UPDATE_UNATTENDED": "0", "LD_PRELOAD": "x"},
        ):
            env = flow.omarchy_update_env()
        self.assertEqual(env["OMARCHY_UPDATE_UNATTENDED"], "1")
        for key in ("OMARCHY_UPDATE_LOGGED", "OMARCHY_UPDATE_LOCK_FD", "LD_PRELOAD"):
            self.assertNotIn(key, env)

    def test_the_update_sees_the_unattended_environment(self) -> None:
        with TempHome() as env:
            seen = env.root / "env.txt"
            with mock.patch.dict(os.environ, {"OMARCHY_UPDATE_LOGGED": "1"}):
                _update, state, _out = self._run(env, f'env > {seen}\n')
            text = seen.read_text(encoding="utf-8")
            self.assertIn("OMARCHY_UPDATE_UNATTENDED=1", text)
            self.assertNotIn("OMARCHY_UPDATE_LOGGED", text)
            self.assertEqual(state["last_result"], "ok")

    def test_a_package_conflict_is_reported_and_nothing_was_installed(self) -> None:
        with TempHome() as env:
            body = (
                'echo "error: unresolvable package conflicts detected" > "$LOG"\n'
                'echo "This upgrade needs an answer. Run omarchy update interactively to give it." >> "$LOG"\n'
                "exit 1\n"
            )
            _update, state, out = self._run(env, body)
            self.assertEqual(state["phase"], "failed")
            self.assertEqual(state["label"], "Package conflict")
            self.assertIn("A package conflict stopped the update", state["detail"])
            self.assertIn("Run omarchy update in a terminal", state["detail"])
            self.assertIn("Nothing was installed", state["detail"])
            self.assertFalse(state["packages_changed"])
            self.assertEqual(state["update_exit_code"], 1)
            self.assertEqual(state["health_results"], [])
            self.assertIn("package conflict", out)

    def test_failure_after_packages_changed_runs_health_and_shows_rollback(self) -> None:
        with TempHome() as env:
            body = (
                self.UPGRADED
                + 'printf "\\033[31mThe update is not finished: its boot files did not pass verification (see above). '
                "Do not reboot until 'omarchy update' completes.\\033[0m\\r\\n\" > \"$LOG\"\n"
                "exit 1\n"
            )
            _update, state, out = self._run(env, body)
            self.assertEqual(state["label"], "Needs attention")
            self.assertEqual(state["last_result"], "install_failed")
            self.assertNotIn("Nothing was installed", state["detail"])
            self.assertIn("could not verify the updated boot files", state["detail"])
            self.assertIn("exited with status 1", state["detail"])
            self.assertIn("1 package change(s) were already applied", state["detail"])
            self.assertTrue(state["packages_changed"])
            self.assertTrue(state["last_update_at"])
            self.assertIn("health_results", state)
            self.assertIn("Health checks passed.", state["detail"])
            self.assertIn("No pre-update snapshot was taken", out)

    def test_signal_exits_after_changes_name_the_signal(self) -> None:
        for code, word in ((129, "hung up"), (130, "interrupted"), (143, "terminated")):
            with self.subTest(code=code), TempHome() as env:
                _update, state, _out = self._run(env, self.UPGRADED + f"exit {code}\n")
                self.assertIn(f"omarchy update was {word}", state["failure_reason"])
                self.assertNotIn("Nothing was installed", state["detail"])
                self.assertEqual(state["label"], "Needs attention")

    def test_unreadable_pacman_log_never_claims_nothing_was_installed(self) -> None:
        with TempHome() as env:
            _update, state, _out = self._run(env, "exit 2\n", pacman_log=False)
            self.assertIsNone(state["packages_changed"])
            self.assertNotIn("Nothing was installed", state["detail"])
            self.assertIn("pacman.log could not be read", state["detail"])

    def test_failure_before_any_package_change_says_nothing_was_installed(self) -> None:
        with TempHome() as env:
            _update, state, _out = self._run(env, 'echo "You need at least 10 GiB free to safely update Omarchy." > "$LOG"\nexit 1\n')
            self.assertEqual(state["label"], "Failed")
            self.assertIn("needs at least 10 GiB free", state["detail"])
            self.assertIn("Nothing was installed", state["detail"])

    def test_mise_and_aur_failures_are_not_a_clean_success(self) -> None:
        with TempHome() as env:
            body = (
                self.UPGRADED
                + "echo \"Some mise tools could not be updated. Review the errors above and run 'omarchy update mise' to retry.\" > \"$LOG\"\n"
                + "echo \"Some AUR packages could not be updated. Review the errors above and run 'omarchy update aur pkgs' to retry.\" >> \"$LOG\"\n"
            )
            _update, state, out = self._run(env, body)
            self.assertEqual(state["phase"], "idle")
            self.assertEqual(state["label"], "Finished with warnings")
            self.assertEqual(state["color"], "orange")
            self.assertEqual(state["last_result"], "warnings")
            self.assertEqual(len(state["update_warnings"]), 2)
            self.assertIn("omarchy update mise", state["detail"])
            self.assertIn("omarchy update aur pkgs", state["detail"])
            self.assertIn("Warning: Some mise tools", out)
            warned = [entry for entry in _history(env) if entry.get("event") == "update_warnings"]
            self.assertEqual(len(warned[-1]["warnings"]), 2)
            self.assertEqual(public_status(load_state())["update_warnings"], state["update_warnings"])

    def test_a_stale_log_from_an_earlier_run_is_not_read(self) -> None:
        with TempHome() as env:
            (env.root / "omarchy-update.log").write_text(
                "Some mise tools could not be updated. Review the errors above and run 'omarchy update mise' to retry.\n",
                encoding="utf-8",
            )
            _update, state, _out = self._run(env, self.UPGRADED)
            self.assertEqual(state["update_warnings"], [])
            self.assertEqual(state["last_result"], "ok")

    def test_translated_messages_are_matched_from_the_installed_catalog(self) -> None:
        with TempHome() as env:
            omarchy = env.root / "omarchy"
            catalog = omarchy / "default" / "i18n" / "de"
            catalog.mkdir(parents=True)
            (catalog / "cli.json").write_text(
                json.dumps({"update.aurUnavailable": "AUR ist nicht verfügbar (Updates werden daher übersprungen)"}),
                encoding="utf-8",
            )
            (env.home / ".config" / "omarchy").mkdir(parents=True)
            (env.home / ".config" / "omarchy" / "language").write_text("de\n", encoding="utf-8")
            body = self.UPGRADED + 'echo "AUR ist nicht verfügbar (Updates werden daher übersprungen)" > "$LOG"\n'
            with mock.patch.dict(os.environ, {"OMARCHY_PATH": str(omarchy)}):
                _update, state, _out = self._run(env, body)
            self.assertEqual(state["update_warnings"], ["The AUR could not be reached, so AUR packages were not updated."])


class ReviewRoundOneTests(unittest.TestCase):
    """Grok review of 8bcdefd."""

    def test_a_long_log_keeps_its_head_and_tail(self) -> None:
        with TempHome() as env:
            log = env.root / "omarchy-update.log"
            filler = "x" * 1023 + "\n"
            with mock.patch("osu.updatelog.MAX_SLICE_BYTES", 64 * 1024), mock.patch("osu.updatelog.HEAD_SLICE_BYTES", 32 * 1024):
                log.write_text(
                    "Snapshots can be selected during boot.\n" + filler * 200 + "Some mise tools could not be updated. Review the errors above and run 'omarchy update mise' to retry.\n",
                    encoding="utf-8",
                )
                text = updatelog.read_since(log, {"exists": False})
                self.assertLessEqual(len(text), 64 * 1024 + 1)
            found = updatelog.analyze(text, "")
            self.assertTrue(found["snapshot_ok"])
            self.assertTrue(found["mise_failed"])

    def test_configured_snapper_without_a_seen_snapshot_is_not_a_clean_success(self) -> None:
        with TempHome() as env:
            update = Updatable(env)
            root_config(env)
            check_now(load(), dry_run=True, runner=PACMAN_IDLE)
            with snapper_present("snapper", "omarchy-snapshot"):
                state, _out = silent(approve, quiet_cfg(snapshot=True), assume_yes=True, runner=PACMAN_IDLE)
            self.assertTrue(update.log.exists())
            self.assertEqual(state["snapshot_status"], "unknown")
            self.assertEqual(state["label"], "Finished with warnings")
            self.assertEqual(state["last_result"], "warnings")
            self.assertIn("could not confirm whether Omarchy took a snapshot", state["detail"])

    def test_a_snapshot_whose_boot_entry_failed_still_counts(self) -> None:
        found = updatelog.analyze(
            "The snapshot was taken but its boot entry could not be built.\nContinuing the update without a snapshot.\n", ""
        )
        self.assertTrue(found["snapshot_boot_entry_failed"])
        verdict = snapshot.verify_taken({"boot-entries": [4]}, {"boot-entries": [4]}, found)
        self.assertEqual(verdict["status"], "taken")
        self.assertIn("boot menu entry could not be built", verdict["detail"])
        self.assertIn("omarchy snapshot list", verdict["detail"])
        self.assertTrue(any("boot menu entry" in line for line in found["warnings"]))
        self.assertFalse(any("without a snapshot" in line for line in found["warnings"]))

    def test_an_unopenable_lock_fails_closed(self) -> None:
        with TempHome() as env:
            lock = env.root / "run" / "omarchy-update.lock"
            lock.parent.mkdir(mode=0o700)
            lock.write_text("", encoding="utf-8")
            with mock.patch("osu.preflight.os.open", side_effect=PermissionError(13, "denied")):
                row = preflight.check_update_lock()
            self.assertTrue(row["blocking"])
            self.assertIn("could not be checked", row["detail"])

    def test_initramfs_warning_is_not_a_boot_verification_failure(self) -> None:
        found = updatelog.analyze("Error: Initramfs generation may have failed. Review logs before restart.\n", "")
        self.assertFalse(found["boot_unverified"])
        self.assertEqual(
            found["warnings"],
            ["Omarchy reports the initramfs may not have been generated. Check the update log before you reboot."],
        )

    def test_a_conflict_after_the_keyring_step_keeps_the_conflict_label(self) -> None:
        with TempHome() as env:
            update = Updatable(env)
            log = env.root / "omarchy-update.log"
            pacman = env.root / "pacman.log"
            pacman.write_text("", encoding="utf-8")
            script(
                update.update,
                'echo "Update signing keys"\n'
                f'echo "[2026] [ALPM] upgraded archlinux-keyring (1 -> 2)" >> {pacman}\n'
                f'echo "error: unresolvable package conflicts detected" > {log}\nexit 1\n',
            )
            check_now(load(), dry_run=True, runner=PACMAN_IDLE)
            state, _out = silent(approve, quiet_cfg(), assume_yes=True, runner=PACMAN_IDLE)
            self.assertEqual(state["label"], "Package conflict")
            self.assertTrue(state["packages_changed"])
            self.assertNotIn("Nothing was installed", state["detail"])
            self.assertIn("A package conflict stopped the update", state["detail"])


class GeminiReviewRoundOneTests(unittest.TestCase):
    """Gemini review of 8bcdefd."""

    def _run(self, env: TempHome, body: str, lines: str = "foo 1 -> 2"):
        update = Updatable(env, lines)
        pacman = env.root / "pacman.log"
        pacman.write_text("", encoding="utf-8")
        script(update.update, f"LOG={env.root / 'omarchy-update.log'}\nPACMAN={pacman}\n{body}")
        check_now(load(), dry_run=True, runner=PACMAN_IDLE)
        return silent(approve, quiet_cfg(), assume_yes=True, runner=PACMAN_IDLE)

    def test_already_running_is_read_from_the_terminal_and_never_health_checked(self) -> None:
        with TempHome() as env:
            # The other update logs a change while this one is refused the lock.
            body = (
                'echo "[2026] [ALPM] upgraded other (1 -> 2)" >> "$PACMAN"\n'
                'echo "An Omarchy update is already running."\nexit 1\n'
            )
            with mock.patch("osu.health.run_checks") as checks:
                state, _out = self._run(env, body)
            checks.assert_not_called()
            self.assertIn("Another Omarchy update was already running", state["detail"])
            self.assertIn("Nothing was installed", state["detail"])
            self.assertFalse(state["packages_changed"])
            self.assertEqual(state["label"], "Failed")

    def test_unverified_boot_files_never_invite_a_reboot(self) -> None:
        with TempHome() as env:
            (env.root / "modules" / platform.release() / "modules.builtin").unlink()
            body = (
                'echo "Update system packages"\n'
                'echo "[2026] [ALPM] upgraded linux (1 -> 2)" >> "$PACMAN"\n'
                "echo \"The update is not finished: its boot files did not pass verification (see above). "
                "Do not reboot until omarchy update completes.\" > \"$LOG\"\nexit 1\n"
            )
            state, _out = self._run(env, body, "linux 1 -> 2")
            self.assertTrue(state["packages_changed"])
            self.assertFalse(state["reboot_needed"])
            self.assertNotIn("Restart to finish", state["detail"])
            self.assertEqual(state["detail"].count("verify the updated boot files"), 1)
            self.assertNotIn("Omarchy could not verify the boot files.", state["detail"])

    def test_a_failed_update_reports_only_what_pacman_changed(self) -> None:
        with TempHome() as env:
            body = (
                'echo "Update signing keys"\n'
                'echo "[2026] [ALPM] upgraded archlinux-keyring (1 -> 2)" >> "$PACMAN"\nexit 1\n'
            )
            before = flow._news_since(load_state())
            state, _out = self._run(env, body, "glibc 1 -> 2")
            # glibc was planned but never installed, so it asks for no restart.
            self.assertTrue(state["packages_changed"])
            self.assertFalse(state["reboot_needed"])
            self.assertEqual(flow._news_since(state), before)
            self.assertTrue(state["pending_items"])
            self.assertTrue(state["last_update_at"])

    def test_numeric_snapshot_with_a_failed_boot_entry_says_so(self) -> None:
        found = {"snapshot_boot_entry_failed": True, "snapshot_failed": True}
        verdict = snapshot.verify_taken({"snapshots-dir": [4]}, {"snapshots-dir": [4, 5]}, found)
        self.assertEqual((verdict["status"], verdict["number"]), ("taken", 5))
        self.assertIn("boot menu entry could not be built", verdict["detail"])

    def test_icon_shape_matches_the_new_labels(self) -> None:
        from osu.accessibility import icon_state

        self.assertEqual(icon_state({"phase": "idle", "label": "Finished with warnings"}), "retry")
        self.assertEqual(icon_state({"phase": "idle", "label": "Package conflict"}), "error")
        self.assertEqual(icon_state({"phase": "idle", "label": "Interrupted"}), "error")

    def test_a_new_check_clears_the_last_update_result(self) -> None:
        with TempHome() as env:
            Updatable(env)
            state = load_state()
            state.update(update_warnings=["old"], failure_reason="old", update_exit_code=1, packages_changed=True)
            save_state(state)
            state = check_now(load(), dry_run=True, runner=PACMAN_IDLE)
            self.assertEqual(state["update_warnings"], [])
            self.assertEqual(state["failure_reason"], "")
            self.assertIsNone(state["update_exit_code"])
            self.assertIsNone(state["packages_changed"])

    def test_a_truncated_transcript_with_the_same_bytes_is_still_read(self) -> None:
        with TempHome() as env:
            log = env.root / "omarchy-update.log"
            log.write_text("same\n", encoding="utf-8")
            before = updatelog.mark(log)
            os.utime(log, ns=(before["mtime_ns"] + 10**9, before["mtime_ns"] + 10**9))
            self.assertEqual(updatelog.read_since(log, before), "")
            self.assertEqual(updatelog.read_since(log, before, truncated=True), "same\n")


class UpdateLogTests(unittest.TestCase):
    def test_truncated_log_is_read_whole_and_appended_log_only_from_the_mark(self) -> None:
        with TempHome() as env:
            log = env.root / "omarchy-update.log"
            log.write_text("Script started on old\nold line\n", encoding="utf-8")
            before = updatelog.mark(log)
            with open(log, "a", encoding="utf-8") as handle:
                handle.write("new line\n")
            self.assertEqual(updatelog.read_since(log, before), "new line\n")
            before = updatelog.mark(log)
            log.write_text("Script started on new\nfresh\n", encoding="utf-8")
            self.assertEqual(updatelog.read_since(log, before), "Script started on new\nfresh\n")
            before = updatelog.mark(log)
            self.assertEqual(updatelog.read_since(log, before), "")
            self.assertIsNone(updatelog.read_since(env.root / "missing.log", before))

    def test_symlinked_or_foreign_log_is_not_read(self) -> None:
        with TempHome() as env:
            real = env.root / "real.log"
            real.write_text("x\n", encoding="utf-8")
            link = env.root / "link.log"
            link.symlink_to(real)
            self.assertIsNone(updatelog.read_since(link, {"exists": False}))
            self.assertEqual(updatelog.mark(link), {"exists": False})
            self.assertIsNone(updatelog.read_since(real, {"exists": False}, owner=os.getuid() + 1))

    def test_terminal_escapes_and_redraws_are_cleaned(self) -> None:
        lines = updatelog.clean_lines("\x1b[32mok\x1b[0m\r\n 10%\r 100% done\n\x1b]3008;start=1\x07after\n")
        self.assertEqual(lines, ["ok", "100% done", "after"])

    def test_pacman_changes_are_counted_only_from_alpm_lines(self) -> None:
        text = (
            "[2026-12-31T10:00:00-0500] [PACMAN] Running 'pacman -Syu'\n"
            "[2026-12-31T10:00:01-0500] [ALPM] transaction started\n"
            "[2026-12-31T10:00:02-0500] [ALPM] upgraded linux (6.1 -> 6.2)\n"
            "[2026-12-31T10:00:02-0500] [ALPM] removed oldpkg (1)\n"
        )
        self.assertEqual(updatelog.package_changes(text), ["upgraded linux", "removed oldpkg"])
        self.assertEqual(updatelog.package_changes(""), [])
        self.assertIsNone(updatelog.package_changes(None))
        found = updatelog.analyze("Update system packages\n", text)
        self.assertTrue(found["packages_changed"])
        self.assertEqual(found["warnings"], [])
        self.assertFalse(updatelog.analyze(None, text)["transcript_read"])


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
            results = preflight.run_preflight(load(), runner=PACMAN_IDLE)
            self.assertEqual(
                [item["name"] for item in results],
                ["power", "disk", "omarchy_update_lock", "pacman_lock", "snapshot"],
            )
            # Snapper is not set up in the temp root: a warning, never a block.
            self.assertEqual(preflight.blocking_reasons(results), [])

    def test_low_battery_blocks_and_charged_battery_passes(self) -> None:
        with TempHome() as env:
            self._battery(env, 20)
            power = self._named(preflight.run_preflight(load(), runner=PACMAN_IDLE), "power")
            self.assertTrue(power["blocking"])
            (env.root / "power" / "BAT0" / "capacity").write_text("80\n", encoding="utf-8")
            power = self._named(preflight.run_preflight(load(), runner=PACMAN_IDLE), "power")
            self.assertTrue(power["ok"])

    def test_configured_battery_threshold_is_used(self) -> None:
        with TempHome() as env:
            self._battery(env, 40)
            cfg = load()
            cfg["wait"]["min_battery_percent"] = 50
            self.assertTrue(self._named(preflight.run_preflight(cfg, runner=PACMAN_IDLE), "power")["blocking"])

    def test_low_disk_blocks(self) -> None:
        with TempHome():
            with mock.patch("osu.conditions.disk_free_gb", return_value=2.0):
                disk = self._named(preflight.run_preflight(load(), runner=PACMAN_IDLE), "disk")
            self.assertTrue(disk["blocking"])
            self.assertIn("2.0 GB", disk["detail"])

    def test_pacman_lock_blocks_whether_stale_or_busy(self) -> None:
        with TempHome() as env:
            (env.root / "db.lck").write_text("", encoding="utf-8")
            stale = self._named(preflight.run_preflight(load(), runner=PACMAN_IDLE), "pacman_lock")
            busy = self._named(preflight.run_preflight(load(), runner=PACMAN_BUSY), "pacman_lock")
            self.assertTrue(stale["blocking"] and busy["blocking"])
            self.assertIn("stale", stale["detail"])
            self.assertIn("running", busy["detail"])
            self.assertTrue((env.root / "db.lck").exists())

    def test_a_held_omarchy_update_lock_blocks(self) -> None:
        with TempHome() as env:
            lock = env.root / "run" / "omarchy-update.lock"
            lock.parent.mkdir(mode=0o700)
            self.assertTrue(preflight.check_update_lock()["ok"])
            lock.write_text("4242\n", encoding="utf-8")
            self.assertTrue(preflight.check_update_lock()["ok"])
            fd = os.open(lock, os.O_RDWR)
            try:
                fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
                row = preflight.check_update_lock()
            finally:
                os.close(fd)
            self.assertTrue(row["blocking"])
            self.assertIn("an Omarchy update is already running", row["detail"])
            self.assertEqual(lock.read_text(encoding="utf-8"), "4242\n")
            self.assertTrue(preflight.check_update_lock()["ok"])

    def test_a_symlinked_omarchy_update_lock_blocks_without_being_followed(self) -> None:
        with TempHome() as env:
            target = env.root / "elsewhere"
            lock = env.root / "run" / "omarchy-update.lock"
            lock.parent.mkdir(mode=0o700)
            lock.symlink_to(target)
            row = preflight.check_update_lock()
            self.assertTrue(row["blocking"])
            self.assertFalse(target.exists())

    def test_a_lock_in_a_folder_that_is_not_private_is_ignored(self) -> None:
        with TempHome() as env:
            lock = env.root / "run" / "omarchy-update.lock"
            lock.parent.mkdir(mode=0o700)
            lock.write_text("", encoding="utf-8")
            os.chmod(lock.parent, 0o777)
            fd = os.open(lock, os.O_RDWR)
            try:
                fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
                self.assertTrue(preflight.check_update_lock()["ok"])
                os.chmod(lock.parent, 0o700)
                self.assertTrue(preflight.check_update_lock()["blocking"])
            finally:
                os.close(fd)

    def test_lock_paths_match_omarchy_update_lock(self) -> None:
        uid = os.geteuid()
        with mock.patch.dict(os.environ, {"XDG_RUNTIME_DIR": f"/run/user/{uid}"}):
            paths = preflight.update_lock_paths()
        self.assertEqual(paths, [Path(f"/run/user/{uid}/omarchy-update.lock"), Path(f"/tmp/omarchy-{uid}/omarchy-update.lock")])
        with mock.patch.dict(os.environ, {"XDG_RUNTIME_DIR": "/custom"}):
            self.assertEqual(preflight.update_lock_paths()[0], Path("/custom/omarchy-update.lock"))

    def test_omarchy_update_force_skips_the_free_space_checks(self) -> None:
        with TempHome():
            with mock.patch("osu.conditions.disk_free_gb", return_value=2.0), mock.patch.dict(
                os.environ, {"OMARCHY_UPDATE_FORCE": "1"}
            ):
                disk = preflight.check_disk(load(), "/", PACMAN_IDLE)
            self.assertTrue(disk["ok"])
            self.assertIn("OMARCHY_UPDATE_FORCE=1", disk["detail"])

    def test_omarchys_own_free_space_gate_is_used_when_installed(self) -> None:
        with TempHome() as env:
            gate = script(env.root / "free-space", "exit 1\n")
            with mock.patch("osu.preflight.FREE_SPACE_COMMAND", str(gate)):
                disk = preflight.check_disk(load(), "/", PACMAN_IDLE)
                self.assertTrue(disk["blocking"])
                self.assertIn("10 GiB", disk["detail"])
                script(gate, "exit 0\n")
                self.assertTrue(preflight.check_disk(load(), "/", PACMAN_IDLE)["ok"])
                with mock.patch("osu.conditions.disk_free_gb", return_value=2.0):
                    self.assertTrue(preflight.check_disk(load(), "/", PACMAN_IDLE)["blocking"])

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
            (env.root / "modules" / platform.release() / "modules.builtin").unlink()
            reboot, detail = health.reboot_needed([])
            self.assertTrue(reboot)
            self.assertIn("was updated or removed", detail)

    def test_reboot_follows_omarchy_update_restart(self) -> None:
        with TempHome() as env:
            # modules.builtin is there but no package owns it any more.
            script(env.pacman_qo, "exit 1\n")
            self.assertIn("updated or removed", health.reboot_needed([])[1])
            calls = []
            owned = lambda argv, timeout=60, **_k: calls.append(list(argv)) or Result(list(argv), 0, "", "")
            self.assertFalse(health.reboot_needed([], runner=owned)[0])
            builtin = env.root / "modules" / platform.release() / "modules.builtin"
            self.assertEqual(calls[-1], [str(env.pacman_qo), "-Qo", "--", str(builtin)])
            flag = env.home / ".local" / "state" / "omarchy" / "reboot-required"
            flag.parent.mkdir(parents=True)
            flag.write_text("", encoding="utf-8")
            self.assertEqual(health.reboot_needed([], runner=owned), (True, "Omarchy marked a reboot as required"))
            flag.unlink()
            proc = env.root / "proc" / "321"
            proc.mkdir()
            (proc / "comm").write_text("Hyprland\n", encoding="utf-8")
            (proc / "exe").symlink_to("/usr/bin/Hyprland")
            self.assertFalse(health.reboot_needed([], runner=owned)[0])
            (proc / "exe").unlink()
            (proc / "exe").symlink_to("/usr/bin/Hyprland (deleted)")
            self.assertEqual(health.reboot_needed([], runner=owned), (True, "Hyprland was updated while it was running"))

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
                ), mock.patch("osu.flow.run_passthrough") as passthrough:
                    state = tick(quiet_cfg(), dry_run=False, runner=PACMAN_IDLE, **kwargs)
                installer.assert_not_called()
                passthrough.assert_not_called()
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
            with mock.patch("osu.flow.run_passthrough") as passthrough:
                state, out = silent(approve, quiet_cfg(snapshot=True), assume_yes=True, runner=PACMAN_IDLE)
            passthrough.assert_not_called()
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
