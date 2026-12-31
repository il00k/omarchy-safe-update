"""Regression tests for the PR #3 fix round 1 findings."""

from __future__ import annotations

import io
import os
import sys
import unittest
from contextlib import redirect_stdout
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "lib"))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from helpers import TempHome
from osu import flow, news, recovery, timer
from osu.config import load
from osu.flow import approve, check_now
from osu.runner import Result, run
from osu.state import iso, load_state, parse_iso, save_state


def runner_for(responses):
    def runner(argv, timeout=60, **_kwargs):
        for size in range(len(argv), 0, -1):
            hit = responses.get(tuple(argv[:size]))
            if hit is not None:
                return Result(list(argv), hit[0], hit[1], "")
        return run(argv, timeout=timeout)

    return runner


PACMAN_IDLE = runner_for({("/usr/bin/pgrep", "-x", "pacman"): (1, "")})
PACMAN_BUSY = runner_for({("/usr/bin/pgrep", "-x", "pacman"): (0, "4242\n")})


def script(path: Path, body: str) -> Path:
    path.write_text("#!/bin/sh\n" + body, encoding="utf-8")
    path.chmod(0o755)
    return path


def quiet_cfg(require_snapshot: bool = False):
    cfg = load()
    cfg["backup"]["require_snapshot"] = require_snapshot
    cfg["health"].update({"network": False, "display": False, "shell": False, "audio": False, "failed_units": False})
    cfg["health"]["retry_seconds"] = 0
    cfg["wait"]["enabled"] = False
    return cfg


def updatable(env: TempHome, line: str = "foo 1 -> 2") -> Path:
    log = env.root / "update.log"
    env.use_check("checkupdates", str(script(env.root / "checkupdates", f"echo '{line}'\n")))
    # Omarchy prints its snapshot heading before it creates the snapshot.
    env.omarchy_update = script(env.root / "omarchy-update", f"echo 'Create system snapshot'\necho ran > {log}\n")
    return log


def silent(fn, *args, **kwargs):
    with redirect_stdout(io.StringIO()) as out:
        result = fn(*args, **kwargs)
    return result, out.getvalue()


def rfc822(stamp: datetime) -> str:
    return stamp.strftime("%a, %d %b %Y %H:%M:%S +0000")


def item(guid: str, published: datetime, description: str, title: str | None = None) -> str:
    return (
        f"<item><title>{title or guid}</title><link>https://archlinux.org/news/{guid}/</link>"
        f"<guid>{guid}</guid><pubDate>{rfc822(published)}</pubDate>"
        f"<description>{description}</description></item>"
    )


def feed(*items: str) -> bytes:
    return (
        '<?xml version="1.0" encoding="utf-8"?><rss version="2.0"><channel><title>Arch</title>'
        + "".join(items)
        + "</channel></rss>"
    ).encode()


def offline(_url: str) -> bytes:
    raise news.FeedError("no network")


def recent(hours: float = 1) -> datetime:
    return datetime.now(timezone.utc) - timedelta(hours=hours)


class OfflineNewsKeepsBlockTests(unittest.TestCase):
    def test_offline_check_keeps_an_unacknowledged_block(self) -> None:
        with TempHome() as env:
            updatable(env)
            env.news_fetcher = lambda _url: feed(item("grub", recent(), "grub requires manual intervention"))
            state = check_now(quiet_cfg(), dry_run=True, runner=PACMAN_IDLE)
            self.assertTrue(state["arch_news_blocking"])
            env.news_fetcher = offline
            state = check_now(quiet_cfg(), dry_run=True, runner=PACMAN_IDLE)
            self.assertTrue(state["arch_news_offline"])
            self.assertIn("could not be checked", state["arch_news_warning"])
            self.assertTrue(state["arch_news_blocking"])
            self.assertEqual([entry["id"] for entry in news.blocking_items(state)], ["grub"])

    def test_offline_check_does_not_keep_an_acknowledged_block(self) -> None:
        previous = {"arch_news_items": [{"id": "grub", "title": "grub", "blocking": True}]}
        result = news.carry_forward(
            {"arch_news_items": [], "arch_news_blocking": False, "arch_news_offline": True},
            previous,
            {"grub"},
        )
        self.assertFalse(result["arch_news_blocking"])
        self.assertTrue(result["arch_news_items"][0]["acknowledged"])

    def test_online_check_keeps_a_block_that_fell_out_of_the_feed(self) -> None:
        previous = {"arch_news_items": [{"id": "grub", "title": "grub", "blocking": True}]}
        fresh = {"arch_news_items": [{"id": "other", "blocking": False}], "arch_news_offline": False}
        result = news.carry_forward(fresh, previous, set())
        self.assertTrue(result["arch_news_blocking"])
        self.assertEqual([entry["id"] for entry in result["arch_news_items"]], ["other", "grub"])


class OfflineUpdateKeepsNewsWindowTests(unittest.TestCase):
    def test_offline_update_does_not_advance_the_news_cutoff(self) -> None:
        with TempHome() as env:
            updatable(env)
            env.news_fetcher = offline
            check_now(quiet_cfg(), dry_run=True, runner=PACMAN_IDLE)
            before = flow._news_since(load_state())
            state, _out = silent(approve, quiet_cfg(), assume_yes=True, runner=PACMAN_IDLE)
            self.assertEqual(state["last_result"], "ok")
            self.assertTrue(state["last_update_at"])
            self.assertFalse(state["arch_news_cutoff_at"])
            self.assertEqual(flow._news_since(state), before)

    def test_post_missed_during_an_outage_still_blocks_after_the_update(self) -> None:
        with TempHome() as env:
            updatable(env)
            env.news_fetcher = lambda _url: feed()
            check_now(quiet_cfg(), dry_run=True, runner=PACMAN_IDLE)
            # Approval's refresh fails, so the update runs with news unchecked.
            stored = load_state()
            stored["arch_news_checked_at"] = iso(recent(3))
            save_state(stored)
            env.news_fetcher = offline
            state, _out = silent(approve, quiet_cfg(), assume_yes=True, runner=PACMAN_IDLE)
            self.assertEqual(state["last_result"], "ok")
            self.assertFalse(state["arch_news_cutoff_at"])
            # A post from during the outage, before the update finished.
            env.news_fetcher = lambda _url: feed(item("missed", recent(1), "requires manual intervention"))
            state = check_now(quiet_cfg(), dry_run=True, runner=PACMAN_IDLE)
            self.assertTrue(state["arch_news_blocking"])

    def test_states_from_before_the_cutoff_use_the_last_update_time(self) -> None:
        stamp = iso(recent(5))
        self.assertEqual(flow._news_since({"last_update_at": stamp}), parse_iso(stamp))
        self.assertIsNone(flow._news_since({"last_update_at": stamp, "arch_news_cutoff_at": ""}))

    def test_offline_update_keeps_an_existing_cutoff(self) -> None:
        old = recent(48)
        state = {"arch_news_cutoff_at": iso(old), "arch_news_offline": True, "arch_news_checked_at": iso(recent(1))}
        flow._advance_news_cutoff(state, flow._news_since(state))
        self.assertEqual(parse_iso(state["arch_news_cutoff_at"]), old.replace(microsecond=0))

    def test_online_update_moves_the_cutoff_to_the_last_online_check(self) -> None:
        with TempHome() as env:
            updatable(env)
            env.news_fetcher = lambda _url: feed()
            check_now(quiet_cfg(), dry_run=True, runner=PACMAN_IDLE)
            state, _out = silent(approve, quiet_cfg(), assume_yes=True, runner=PACMAN_IDLE)
            self.assertEqual(state["last_result"], "ok")
            self.assertTrue(state["arch_news_cutoff_at"])
            self.assertEqual(state["arch_news_cutoff_at"], state["arch_news_checked_at"])
            self.assertLessEqual(parse_iso(state["arch_news_cutoff_at"]), parse_iso(state["last_update_at"]))


class ApprovalRefreshesNewsTests(unittest.TestCase):
    def test_a_post_published_after_the_check_blocks_approval(self) -> None:
        with TempHome() as env:
            log = updatable(env)
            env.news_fetcher = lambda _url: feed()
            check_now(quiet_cfg(), dry_run=True, runner=PACMAN_IDLE)
            env.news_fetcher = lambda _url: feed(item("late", recent(0.1), "requires manual intervention"))
            asked = []
            state, out = silent(approve, quiet_cfg(), runner=PACMAN_IDLE, confirmer=lambda text: asked.append(text) or True)
            self.assertEqual(asked, [])
            self.assertFalse(log.exists())
            self.assertTrue(state["arch_news_blocking"])
            self.assertIn("manual intervention", out)

    def test_an_offline_refresh_keeps_the_existing_block(self) -> None:
        with TempHome() as env:
            log = updatable(env)
            env.news_fetcher = lambda _url: feed(item("grub", recent(), "requires manual intervention"))
            check_now(quiet_cfg(), dry_run=True, runner=PACMAN_IDLE)
            env.news_fetcher = offline
            state, _out = silent(approve, quiet_cfg(), assume_yes=True, runner=PACMAN_IDLE)
            self.assertFalse(log.exists())
            self.assertTrue(state["arch_news_blocking"])
            self.assertTrue(state["arch_news_offline"])


class AurRebootTests(unittest.TestCase):
    def test_an_aur_driver_update_keeps_its_reboot_notice(self) -> None:
        with TempHome() as env:
            updatable(env)
            cfg = quiet_cfg()
            cfg["categories"]["aur"] = True
            check_now(cfg, dry_run=True, runner=PACMAN_IDLE)
            stored = load_state()
            stored["categories"]["aur"] = ["nvidia-470xx-dkms 1 -> 2"]
            save_state(stored)
            state, _out = silent(approve, cfg, assume_yes=True, runner=PACMAN_IDLE)
            self.assertEqual(state["last_result"], "ok")
            self.assertTrue(state["reboot_needed"])
            self.assertIn("Restart to finish", state["detail"])

    def test_no_aur_update_means_no_reboot_notice(self) -> None:
        with TempHome() as env:
            updatable(env)
            cfg = quiet_cfg()
            cfg["categories"]["aur"] = True
            check_now(cfg, dry_run=True, runner=PACMAN_IDLE)
            state, _out = silent(approve, cfg, assume_yes=True, runner=PACMAN_IDLE)
            self.assertFalse(state["reboot_needed"])


class FullTextNewsMatchTests(unittest.TestCase):
    def test_intervention_phrase_past_the_display_cut_is_found(self) -> None:
        text = "x " * 400 + "this requires manual intervention"
        items = news.parse_feed(feed(item("long", recent(), text)))
        self.assertTrue(items[0]["manual_intervention"])
        self.assertLessEqual(len(items[0]["summary"]), 600)
        self.assertNotIn("manual intervention", items[0]["summary"])

    def test_long_title_is_matched_in_full(self) -> None:
        title = "t" * 210 + " manual intervention"
        items = news.parse_feed(feed(item("title", recent(), "nothing", title=title)))
        self.assertTrue(items[0]["manual_intervention"])
        self.assertEqual(len(items[0]["title"]), 200)


class SnapshotRollbackClaimTests(unittest.TestCase):
    def _failing_health(self, env: TempHome, cfg):
        cfg["health"]["failed_units"] = True
        calls = {"n": 0}

        def runner(argv, timeout=60, **_kwargs):
            if argv[:2] == ["systemctl", "--failed"]:
                calls["n"] += 1
                out = "" if calls["n"] == 1 else "bluetooth.service loaded failed failed bt\n"
                return Result(list(argv), 0, out, "")
            if argv[:3] == ["systemctl", "--user", "--failed"]:
                return Result(list(argv), 0, "", "")
            return PACMAN_IDLE(argv, timeout)

        return silent(approve, cfg, assume_yes=True, runner=runner)

    def test_rollback_is_claimed_only_after_a_snapshot(self) -> None:
        with TempHome() as env:
            updatable(env)
            check_now(quiet_cfg(), dry_run=True, runner=PACMAN_IDLE)
            plan = {"strategy": "omarchy", "configured": True, "detail": "Omarchy will snapshot first."}
            seen = [{"boot-entries": [4]}, {"boot-entries": [4, 5]}]
            with mock.patch("osu.snapshot.snapshot_plan", return_value=plan), mock.patch(
                "osu.snapshot.root_snapshots", side_effect=seen
            ), mock.patch("osu.snapshot.boot_backend", return_value="limine"):
                state, out = self._failing_health(env, quiet_cfg(require_snapshot=True))
            self.assertTrue(state["snapshot_taken"])
            self.assertEqual(state["snapshot_number"], 5)
            self.assertIn("Limine boot menu", state["detail"])
            self.assertIn("Limine boot menu", out)
            self.assertIn("omarchy snapshot boot 5", out)
            self.assertIn("omarchy snapshot restore 5", out)

    def test_no_snapshot_says_so(self) -> None:
        with TempHome() as env:
            updatable(env)
            check_now(quiet_cfg(), dry_run=True, runner=PACMAN_IDLE)
            state, out = self._failing_health(env, quiet_cfg(require_snapshot=False))
            self.assertFalse(state["snapshot_taken"])
            self.assertEqual(state["snapshot_status"], "not_taken")
            self.assertIn("No pre-update snapshot was taken", state["detail"])
            self.assertNotIn("Rollback:", state["detail"])
            self.assertNotIn("Limine", out)

    def test_unconfirmed_snapshot_is_not_claimed_but_points_to_both_menus(self) -> None:
        with TempHome() as env:
            updatable(env)
            check_now(quiet_cfg(), dry_run=True, runner=PACMAN_IDLE)
            plan = {"strategy": "omarchy", "configured": True, "detail": "Omarchy will snapshot first."}
            with mock.patch("osu.snapshot.snapshot_plan", return_value=plan):
                state, out = self._failing_health(env, quiet_cfg(require_snapshot=True))
            self.assertFalse(state["snapshot_taken"])
            self.assertEqual(state["snapshot_status"], "unknown")
            self.assertIn("could not be confirmed", state["detail"])
            self.assertIn("Limine", out)
            self.assertIn("omarchy snapshot boot <N>", out)


class ExecutableAllowlistTests(unittest.TestCase):
    def test_only_plain_paths_pass(self) -> None:
        for good in ("/home/u/.local/bin/omarchy-safe-update", "omarchy-safe-update", "/opt/osu-1.1/bin/x_y+z"):
            self.assertTrue(timer._executable_safe(good), good)
        for bad in (
            "|/bin/sh",
            "$HOME/bin/x",
            "${HOME}/x",
            "/bin/x;rm",
            "/bin/a b",
            "/bin/x%h",
            "'/bin/x'",
            '"/bin/x"',
            "/bin/x\\y",
            "@/bin/x",
            "-/bin/x",
            "+/bin/x",
            "!/bin/x",
            ":/bin/x",
            ".hidden",
            "",
            "/bin/x\n",
        ):
            self.assertFalse(timer._executable_safe(bad), repr(bad))

    def test_unsafe_override_is_ignored(self) -> None:
        with TempHome(), mock.patch.dict(os.environ, {"OSU_EXECUTABLE": "|/bin/sh"}):
            self.assertNotEqual(timer.executable(), "|/bin/sh")


class RecoveryWordingTests(unittest.TestCase):
    def test_pacman_running_or_unknown_is_not_stated_as_certain(self) -> None:
        with TempHome() as env:
            (env.root / "db.lck").write_text("", encoding="utf-8")
            found = recovery.detect({}, PACMAN_BUSY)
            self.assertTrue(found["pacman_running"])
            self.assertIn("pacman is running or could not be verified", found["summary"])
            self.assertNotIn("right now", found["summary"])




class LateNewsRecheckTests(unittest.TestCase):
    """Bugbot: a post published after the approval prompt opened must still stop the update."""

    BLOCKING = "requires manual intervention"

    def test_a_post_published_during_the_prompt_stops_after_yes(self) -> None:
        with TempHome() as env:
            log = updatable(env)
            env.news_fetcher = lambda _url: feed()
            check_now(quiet_cfg(), dry_run=True, runner=PACMAN_IDLE)

            def confirm(_text: str) -> bool:
                env.news_fetcher = lambda _url: feed(item("late", recent(0.1), self.BLOCKING))
                return True

            state, out = silent(approve, quiet_cfg(), runner=PACMAN_IDLE, confirmer=confirm)
            self.assertFalse(log.exists())
            self.assertFalse(state["approved_at"])
            self.assertTrue(state["arch_news_blocking"])
            self.assertNotEqual(state["phase"], "installing")
            self.assertIn("manual intervention", out)
            self.assertIn("ack-news", out)
            saved = load_state()
            self.assertFalse(saved["approved_at"])
            self.assertTrue(saved["arch_news_blocking"])

    def test_an_offline_refresh_after_yes_does_not_block_without_a_known_post(self) -> None:
        with TempHome() as env:
            log = updatable(env)
            env.news_fetcher = lambda _url: feed()
            check_now(quiet_cfg(), dry_run=True, runner=PACMAN_IDLE)

            def confirm(_text: str) -> bool:
                env.news_fetcher = offline
                return True

            state, _out = silent(approve, quiet_cfg(), runner=PACMAN_IDLE, confirmer=confirm)
            self.assertTrue(log.exists())
            self.assertEqual(state["last_result"], "ok")

    def _assert_stopped_before_install(self, env: TempHome, log: Path, state, out: str) -> None:
        self.assertFalse(log.exists())
        self.assertIn(state["phase"], {"ready", "idle"})
        self.assertFalse(state["approved_at"])
        self.assertTrue(state["arch_news_blocking"])
        self.assertIn("Nothing was installed", state["detail"])
        self.assertIn("ack-news", out)
        saved = load_state()
        self.assertIn(saved["phase"], {"ready", "idle"})
        self.assertFalse(saved["approved_at"])

    def test_a_post_published_during_the_backup_stops_before_omarchy_update(self) -> None:
        with TempHome() as env:
            log = updatable(env)
            env.news_fetcher = lambda _url: feed()
            check_now(quiet_cfg(), dry_run=True, runner=PACMAN_IDLE)
            real_backup = flow.backup.create_backup

            def backup_then_post():
                result = real_backup()
                env.news_fetcher = lambda _url: feed(item("late", recent(0.1), self.BLOCKING))
                return result

            with mock.patch("osu.backup.create_backup", side_effect=backup_then_post):
                state, out = silent(approve, quiet_cfg(), assume_yes=True, runner=PACMAN_IDLE)
            self._assert_stopped_before_install(env, log, state, out)

    def test_an_existing_block_in_state_stops_install_even_offline(self) -> None:
        with TempHome() as env:
            log = updatable(env)
            env.news_fetcher = lambda _url: feed()
            check_now(quiet_cfg(), dry_run=True, runner=PACMAN_IDLE)
            state = load_state()
            state["arch_news_items"] = [
                {"id": "grub", "title": "grub", "link": "https://archlinux.org/news/grub/", "blocking": True}
            ]
            state["arch_news_blocking"] = True
            state["approved_at"] = iso()
            save_state(state)
            env.news_fetcher = offline
            with flow.exclusive_lock():
                result, out = silent(flow._install, quiet_cfg(), load_state(), dry_run=False, runner=PACMAN_IDLE)
            self._assert_stopped_before_install(env, log, result, out)
            self.assertTrue(result["arch_news_offline"])
            self.assertIn("grub", out)


    def test_a_cancel_during_the_last_news_fetch_stops_before_omarchy_update(self) -> None:
        with TempHome() as env:
            log = updatable(env)
            env.news_fetcher = lambda _url: feed()
            check_now(quiet_cfg(), dry_run=True, runner=PACMAN_IDLE)
            real_refresh = flow._refresh_news
            calls = {"n": 0}

            def refresh_then_cancel(state):
                real_refresh(state)
                calls["n"] += 1
                # The third refresh is _install()'s, after the backup.
                if calls["n"] == 3:
                    flow.cancel_flag().parent.mkdir(parents=True, exist_ok=True)
                    flow.cancel_flag().write_text("1", encoding="utf-8")

            with mock.patch("osu.flow._refresh_news", side_effect=refresh_then_cancel):
                state, _out = silent(approve, quiet_cfg(), assume_yes=True, runner=PACMAN_IDLE)
            self.assertEqual(calls["n"], 3)
            self.assertFalse(log.exists())
            self.assertEqual(state["detail"], "Cancelled. Nothing was installed.")
            self.assertNotIn("install_start", [entry.get("event") for entry in _history(env)])


def _history(env: TempHome) -> list[dict]:
    import json

    from osu.state import history_file

    path = history_file()
    if not path.exists():
        return []
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]



class GeminiReviewTests(unittest.TestCase):
    """Regressions for the Gemini security review of b7305fc..0b076d8."""

    def test_a_known_block_survives_the_post_aging_out_while_still_listed(self) -> None:
        previous = {"arch_news_items": [{"id": "grub", "title": "grub", "blocking": True}]}
        result = {
            "arch_news_items": [{"id": "grub", "title": "grub", "blocking": False, "recent": False}],
            "arch_news_blocking": False,
            "arch_news_offline": False,
        }
        merged = news.carry_forward(result, previous, set())
        self.assertTrue(merged["arch_news_blocking"])
        self.assertEqual([item["id"] for item in merged["arch_news_items"]], ["grub"])
        self.assertFalse(news.carry_forward(result, previous, {"grub"})["arch_news_blocking"])

    def test_an_aged_block_still_stops_approval_end_to_end(self) -> None:
        with TempHome() as env:
            log = updatable(env)
            env.news_fetcher = lambda _url: feed(item("grub", recent(24 * 29), "requires manual intervention"))
            check_now(quiet_cfg(), dry_run=True, runner=PACMAN_IDLE)
            self.assertTrue(load_state()["arch_news_blocking"])
            with mock.patch("osu.news.LOOKBACK_DAYS", 28):
                state, _out = silent(approve, quiet_cfg(), assume_yes=True, runner=PACMAN_IDLE)
            self.assertFalse(log.exists())
            self.assertTrue(state["arch_news_blocking"])

    def test_an_out_of_range_pub_date_fails_closed(self) -> None:
        self.assertEqual(news._published("Fri, 31 Dec 9999 23:59:59 -2359"), "")
        raw = feed(
            "<item><title>odd</title><link>https://archlinux.org/news/odd/</link><guid>odd</guid>"
            "<pubDate>Fri, 31 Dec 9999 23:59:59 -2359</pubDate>"
            "<description>requires manual intervention</description></item>"
        )
        result = news.gate(last_update=recent(1), acknowledged=set(), fetcher=lambda _url: raw)
        self.assertTrue(result["arch_news_blocking"])

    def test_snap_pac_skip_is_scrubbed(self) -> None:
        from osu.runner import scrubbed_env

        with mock.patch.dict(os.environ, {"SNAP_PAC_SKIP": "y"}):
            self.assertNotIn("SNAP_PAC_SKIP", scrubbed_env())

    def test_a_lingering_cancel_flag_stops_a_waiting_approval(self) -> None:
        with TempHome() as env:
            updatable(env)
            check_now(quiet_cfg(), dry_run=True, runner=PACMAN_IDLE)
            state = load_state()
            state.update(phase="waiting", approved_at=iso(), retry_needed=True)
            save_state(state)
            flow.cancel_flag().parent.mkdir(parents=True, exist_ok=True)
            flow.cancel_flag().write_text("1\n", encoding="utf-8")
            with flow.exclusive_lock():
                result = flow._continue_waiting(quiet_cfg(), load_state(), dry_run=True, runner=PACMAN_IDLE, interactive=False)
            self.assertEqual(result["phase"], "ready")
            self.assertFalse(result["approved_at"])
            self.assertFalse(flow.cancel_flag().exists())

    def test_a_news_block_at_approval_drops_an_earlier_approval(self) -> None:
        with TempHome() as env:
            updatable(env)
            env.news_fetcher = lambda _url: feed()
            check_now(quiet_cfg(), dry_run=True, runner=PACMAN_IDLE)
            state = load_state()
            state.update(phase="waiting", approved_at=iso(), retry_needed=True)
            save_state(state)
            env.news_fetcher = lambda _url: feed(item("late", recent(0.1), "requires manual intervention"))
            state, _out = silent(approve, quiet_cfg(), assume_yes=True, runner=PACMAN_IDLE)
            self.assertFalse(state["approved_at"])
            self.assertFalse(load_state()["approved_at"])

    def test_a_failed_update_clears_the_approval(self) -> None:
        with TempHome() as env:
            updatable(env)
            env.omarchy_update = script(env.root / "omarchy-update", "exit 3\n")
            check_now(quiet_cfg(), dry_run=True, runner=PACMAN_IDLE)
            state, _out = silent(approve, quiet_cfg(), assume_yes=True, runner=PACMAN_IDLE)
            self.assertEqual(state["phase"], "failed")
            self.assertFalse(state["approved_at"])


if __name__ == "__main__":
    unittest.main()
