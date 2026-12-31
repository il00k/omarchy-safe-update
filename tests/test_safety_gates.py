from __future__ import annotations

import io
import json
import os
import platform
import re
import subprocess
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
from osu import health, news, preflight, recovery, snapshot
from osu.cli import main
from osu.config import load
from osu.flow import acknowledge_news, approve, check_now, recover, tick
from osu.risk import classify, parse_pending
from osu.runner import Result, run
from osu.state import exclusive_lock, load_state, public_status, save_state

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


PACMAN_IDLE = runner_for({("pgrep", "-x", "pacman"): (1, "")})
PACMAN_BUSY = runner_for({("pgrep", "-x", "pacman"): (0, "4242\n")})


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
        os.environ["OSU_CHECKUPDATES"] = str(self.checker)
        os.environ["OSU_OMARCHY_UPDATE"] = str(self.update)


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
            self.assertIn(f"sudo rm {lock}", " ".join(found["steps"]))
            self.assertIn("Limine", " ".join(found["steps"]))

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
            os.environ["OSU_CHECKUPDATES"] = str(script(env.root / "checkupdates", f"touch {marker}\n"))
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
            self.assertIn(f"sudo rm {lock}", out)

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

    def test_omarchy_managed_snapshot_is_not_duplicated(self) -> None:
        with TempHome() as env:
            self._root_config(env)
            os.environ["OSU_OMARCHY_UPDATE"] = str(script(env.root / "omarchy-update", "omarchy-snapshot create\n"))
            with mock.patch("osu.snapshot.which", self._which("snapper", "omarchy-snapshot")):
                plan = snapshot.detect_strategy()
            self.assertEqual(plan["strategy"], "omarchy-managed")
            self.assertTrue(plan["ok"])

    def test_missing_snapper_config_is_unavailable(self) -> None:
        with TempHome():
            with mock.patch("osu.snapshot.which", self._which("snapper", "omarchy-snapshot")):
                plan = snapshot.detect_strategy()
            self.assertEqual(plan["strategy"], "unavailable")
            self.assertFalse(plan["ok"])

    def test_snap_pac_hook_counts_as_a_snapshot(self) -> None:
        with TempHome() as env:
            self._root_config(env)
            hooks = env.root / "alpm-hooks"
            hooks.mkdir()
            (hooks / "05-snap-pac-pre.hook").write_text("", encoding="utf-8")
            os.environ["OSU_OMARCHY_UPDATE"] = str(script(env.root / "omarchy-update", "pacman -Syu\n"))
            with mock.patch("osu.snapshot.which", self._which("snapper")):
                self.assertEqual(snapshot.detect_strategy()["strategy"], "pacman-hook")

    def test_without_omarchy_snapshot_this_app_takes_one(self) -> None:
        with TempHome() as env:
            self._root_config(env)
            os.environ["OSU_OMARCHY_UPDATE"] = str(script(env.root / "omarchy-update", "pacman -Syu\n"))
            with mock.patch("osu.snapshot.which", self._which("snapper", "omarchy-snapshot")):
                self.assertEqual(snapshot.detect_strategy()["strategy"], "osu-managed")

    def test_create_argv_is_constant_sudo_snapper(self) -> None:
        argv = list(snapshot.CREATE_ARGV)
        self.assertEqual(argv[:2], ["sudo", "snapper"])
        self.assertTrue(all("/" not in part for part in argv))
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

    def test_omarchy_managed_update_never_calls_snapper_itself(self) -> None:
        with TempHome() as env:
            update = Updatable(env)
            update.update.write_text(f"#!/bin/sh\n# omarchy-snapshot create\necho ran > {update.log}\n", encoding="utf-8")
            self._root_config(env)
            check_now(load(), dry_run=True, runner=PACMAN_IDLE)
            created = mock.Mock()
            with mock.patch("osu.snapshot.which", self._which("snapper", "omarchy-snapshot")), mock.patch(
                "osu.snapshot.create_snapshot", created
            ):
                state, _out = silent(approve, quiet_cfg(snapshot=True), assume_yes=True, runner=PACMAN_IDLE)
            created.assert_not_called()
            self.assertTrue(update.log.exists())
            self.assertEqual(state["snapshot_strategy"], "omarchy-managed")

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

    def _news_on(self, fetcher):
        os.environ.pop("OSU_SKIP_NEWS", None)
        return mock.patch("osu.news.fetch_feed", fetcher)

    def test_blocking_news_stops_approve_until_acknowledged(self) -> None:
        with TempHome() as env:
            update = Updatable(env)
            with self._news_on(lambda _url: FEED), mock.patch("osu.news.datetime") as fake_dt:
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
            with self._news_on(offline):
                state = check_now(load(), dry_run=True, runner=PACMAN_IDLE)
            self.assertTrue(state["arch_news_offline"])
            self.assertIn("could not be checked", state["detail"])
            silent(approve, quiet_cfg(), assume_yes=True, runner=PACMAN_IDLE)
            self.assertTrue(update.log.exists())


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
            os.environ["OSU_OMARCHY_UPDATE"] = str(script(env.root / "u", "pacman -Syu\n"))
            keyring = preflight.check_keyring(["archlinux-keyring 1 -> 2"])
            self.assertTrue(keyring["ok"])
            self.assertIn("same full upgrade", keyring["detail"])
            os.environ["OSU_OMARCHY_UPDATE"] = str(script(env.root / "u", "omarchy-update-keyring\n"))
            self.assertIn("omarchy update refreshes", preflight.check_keyring([])["detail"])

    def test_blocking_preflight_stops_install_and_download(self) -> None:
        with TempHome() as env:
            update = Updatable(env)
            downloaded = env.root / "downloaded"
            os.environ["OSU_DOWNLOAD"] = str(script(env.root / "download", f"touch {downloaded}\n"))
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
        runner = runner_for({("systemctl", "--user", "--failed"): (0, "waybar.service loaded failed failed bar\n")})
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
            clean = runner_for({("pgrep", "-x", "pacman"): (1, ""), ("systemctl", "--user", "--failed"): (0, "")})

            def runner(argv, timeout=60, **kwargs):
                # The baseline runs before the update, health after it.
                if argv[:2] == ["systemctl", "--failed"]:
                    calls["n"] += 1
                    return (clean if calls["n"] == 1 else failed_after)(argv, timeout)
                return clean(argv, timeout)

            state, out = silent(approve, cfg, assume_yes=True, runner=runner)
            self.assertEqual(state["label"], "Needs attention")
            self.assertIn("Limine boot menu", state["detail"])
            self.assertIn("Limine boot menu", out)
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


if __name__ == "__main__":
    unittest.main()
