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
from osu import flow, news, recovery, snapshot, timer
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
    env.omarchy_update = script(env.root / "omarchy-update", f"echo ran > {log}\n")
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
            plan = {"strategy": "osu-managed", "ok": True, "detail": "This app takes a snapshot."}
            with mock.patch("osu.snapshot.detect_strategy", return_value=plan), mock.patch(
                "osu.snapshot.create_snapshot", return_value=(True, "Took snapshot 7.")
            ):
                state, out = self._failing_health(env, quiet_cfg(require_snapshot=True))
            self.assertTrue(state["snapshot_taken"])
            self.assertIn("Limine boot menu", state["detail"])
            self.assertIn("Limine boot menu", out)

    def test_no_snapshot_says_so(self) -> None:
        with TempHome() as env:
            updatable(env)
            check_now(quiet_cfg(), dry_run=True, runner=PACMAN_IDLE)
            state, out = self._failing_health(env, quiet_cfg(require_snapshot=False))
            self.assertFalse(state["snapshot_taken"])
            self.assertIn("No pre-update snapshot was taken", state["detail"])
            self.assertNotIn("Rollback is available", state["detail"])
            self.assertNotIn("Limine", out)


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


class HookDirsFailClosedTests(unittest.TestCase):
    SNAP_PAC = (
        "[Trigger]\nOperation = Upgrade\nOperation = Install\nOperation = Remove\nType = Package\nTarget = *\n\n"
        "[Action]\nWhen = PreTransaction\nExec = /usr/share/libalpm/scripts/snap-pac pre\nAbortOnFail\n"
    )

    def _hook(self, env: TempHome) -> None:
        folder = env.root / "usr-alpm-hooks"
        folder.mkdir(exist_ok=True)
        (folder / "05-snap-pac-pre.hook").write_text(self.SNAP_PAC, encoding="utf-8")

    def test_repeated_hookdir_keeps_its_last_position(self) -> None:
        with TempHome() as env:
            a, b = env.root / "a", env.root / "b"
            (env.root / "pacman.conf").write_text(
                f"[options]\nHookDir = {a}\nHookDir = {b}\nHookDir = {a}\n", encoding="utf-8"
            )
            self.assertEqual(snapshot.hook_dirs(), (env.root / "usr-alpm-hooks", b, a))

    def test_include_in_options_fails_closed(self) -> None:
        with TempHome() as env:
            self._hook(env)
            self.assertIn("05-snap-pac-pre.hook", snapshot.effective_hooks())
            (env.root / "pacman.conf").write_text(
                "[options]\nInclude = /etc/pacman.d/extra.conf\n", encoding="utf-8"
            )
            with self.assertRaises(snapshot.HookDirsUnknown):
                snapshot.hook_dirs()
            self.assertEqual(snapshot.effective_hooks(), {})
            self.assertFalse(snapshot.pacman_hook_takes_snapshot())

    def test_unlistable_folder_fails_closed_and_missing_one_is_skipped(self) -> None:
        with TempHome() as env:
            self._hook(env)
            missing = env.root / "missing"
            self.assertIn(
                "05-snap-pac-pre.hook",
                snapshot.effective_hooks((env.root / "usr-alpm-hooks", missing)),
            )
            real_iterdir = Path.iterdir

            def iterdir(path):
                if path == env.root / "alpm-hooks":
                    raise PermissionError("denied")
                return real_iterdir(path)

            with mock.patch.object(Path, "iterdir", iterdir):
                self.assertEqual(snapshot.effective_hooks(), {})


class RecoveryWordingTests(unittest.TestCase):
    def test_pacman_running_or_unknown_is_not_stated_as_certain(self) -> None:
        with TempHome() as env:
            (env.root / "db.lck").write_text("", encoding="utf-8")
            found = recovery.detect({}, PACMAN_BUSY)
            self.assertTrue(found["pacman_running"])
            self.assertIn("pacman is running or could not be verified", found["summary"])
            self.assertNotIn("right now", found["summary"])


if __name__ == "__main__":
    unittest.main()
