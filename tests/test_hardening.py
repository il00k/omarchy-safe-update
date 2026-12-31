"""Regression tests for scoped news acknowledgement and the v1.1 low-severity hardening."""

from __future__ import annotations

import io
import os
import sys
import unittest
from contextlib import redirect_stdout
from datetime import datetime, timezone
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "lib"))
sys.path.insert(0, str(ROOT / "tests"))

from helpers import TempHome
from osu import check, config, flow, menu, news, recovery, snapshot, timer
from osu.cli import main
from osu.config import ConfigError, load
from osu.flow import acknowledge_news, approve, check_now
from osu.paths import history_file
from osu.runner import Result
from osu.state import load_state, save_state
from osu.validate import valid_http_url, valid_port
from test_safety_gates import PACMAN_IDLE, Updatable, quiet_cfg, script, silent

NOW = datetime(2026, 12, 30, 12, 0, tzinfo=timezone.utc)
A_ID = "tag:archlinux.org,2026-12-28:/news/a/"
B_ID = "tag:archlinux.org,2026-12-29:/news/b/"
UNSAFE = "[\x00-\x09\x0b-\x1f\x7f-\x9f\u202a-\u202e\u2066-\u2069]"


def item(post_id: str, published: str, title: str = "foo requires manual intervention") -> str:
    return (
        f"<item><title>{title}</title><link>https://archlinux.org/news/{post_id[-3:-1]}/</link>"
        f"<description>Do the thing.</description><pubDate>{published}</pubDate>"
        f'<guid isPermaLink="false">{post_id}</guid></item>'
    )


def feed(*items: str) -> bytes:
    return (
        '<?xml version="1.0" encoding="utf-8"?><rss version="2.0"><channel><title>Arch</title>'
        + "".join(items)
        + "</channel></rss>"
    ).encode()


A_ITEM = item(A_ID, "Mon, 28 Dec 2026 10:00:00 +0000", "a requires manual intervention")
B_ITEM = item(B_ID, "Tue, 29 Dec 2026 10:00:00 +0000", "b requires manual intervention")


def blocking_state(*ids: str) -> None:
    state = load_state()
    state["arch_news_items"] = [{"id": post_id, "title": post_id, "link": "", "blocking": True} for post_id in ids]
    state["arch_news_blocking"] = bool(ids)
    save_state(state)


def checked_with_news(env: TempHome, raw: bytes) -> dict:
    env.news_fetcher = lambda _url: raw
    with mock.patch("osu.news.datetime") as fake_dt:
        fake_dt.now.return_value = NOW
        fake_dt.fromisoformat = datetime.fromisoformat
        return check_now(load(), dry_run=True, runner=PACMAN_IDLE)


class ScopedNewsAcknowledgementTests(unittest.TestCase):
    def test_new_post_after_acknowledging_a_by_id_still_blocks_approve(self) -> None:
        with TempHome() as env:
            update = Updatable(env)
            state = checked_with_news(env, feed(A_ITEM))
            self.assertEqual([entry["id"] for entry in news.blocking_items(state)], [A_ID])
            # Post B lands before the user acknowledges what they read (A).
            state = checked_with_news(env, feed(B_ITEM, A_ITEM))
            self.assertEqual({entry["id"] for entry in news.blocking_items(state)}, {A_ID, B_ID})
            (code, acked), _out = silent(acknowledge_news, assume_yes=True, ids=[A_ID])
            self.assertEqual(code, 0)
            self.assertEqual(acked["arch_news_acknowledged_ids"], [A_ID])
            self.assertTrue(acked["arch_news_blocking"])
            self.assertEqual([entry["id"] for entry in news.blocking_items(acked)], [B_ID])
            # A re-check keeps B blocking, and approve refuses.
            state = checked_with_news(env, feed(B_ITEM, A_ITEM))
            self.assertEqual([entry["id"] for entry in news.blocking_items(state)], [B_ID])
            _state, out = silent(approve, quiet_cfg(), assume_yes=True, runner=PACMAN_IDLE)
            self.assertFalse(update.log.exists())
            self.assertIn("ack-news", out)
            # Acknowledging B too finally lets approve run.
            (code, _acked), _out = silent(acknowledge_news, assume_yes=True, ids=[B_ID])
            self.assertEqual(code, 0)
            silent(approve, quiet_cfg(), assume_yes=True, runner=PACMAN_IDLE)
            self.assertTrue(update.log.exists())

    def test_post_arriving_while_the_prompt_is_open_is_not_acknowledged(self) -> None:
        for ids in (None, [A_ID]):
            with self.subTest(ids=ids), TempHome():
                blocking_state(A_ID)

                def confirm(_text: str) -> bool:
                    blocking_state(A_ID, B_ID)
                    return True

                (code, state), _out = silent(acknowledge_news, confirmer=confirm, ids=ids)
                self.assertEqual(code, 0)
                self.assertEqual(state["arch_news_acknowledged_ids"], [A_ID])
                self.assertTrue(load_state()["arch_news_blocking"])
                self.assertEqual([entry["id"] for entry in news.blocking_items(load_state())], [B_ID])

    def test_empty_or_unknown_only_ids_acknowledge_nothing(self) -> None:
        for ids in ([], [""], ["  "], ["tag:unknown"]):
            with self.subTest(ids=ids), TempHome():
                blocking_state(A_ID)
                (code, _state), _out = silent(acknowledge_news, assume_yes=True, ids=ids)
                self.assertEqual(code, 1)
                state = load_state()
                self.assertTrue(state["arch_news_blocking"])
                self.assertFalse(state.get("arch_news_acknowledged_ids"))

    def test_known_and_unknown_ids_acknowledge_only_the_known_post(self) -> None:
        with TempHome():
            blocking_state(A_ID, B_ID)
            (code, state), out = silent(acknowledge_news, assume_yes=True, ids=[A_ID, "tag:unknown"])
            self.assertEqual(code, 0)
            self.assertIn("Ignoring 1 id", out)
            self.assertEqual(state["arch_news_acknowledged_ids"], [A_ID])
            self.assertTrue(state["arch_news_blocking"])

    def test_cli_passes_repeatable_ids(self) -> None:
        with TempHome():
            blocking_state(A_ID, B_ID)
            with redirect_stdout(io.StringIO()):
                code = main(["ack-news", "--yes", "--id", A_ID, "--id", B_ID])
            self.assertEqual(code, 0)
            self.assertFalse(load_state()["arch_news_blocking"])
        with TempHome():
            blocking_state(A_ID, B_ID)
            with redirect_stdout(io.StringIO()):
                code = main(["ack-news", "--yes", "--id", B_ID])
            self.assertEqual(code, 0)
            self.assertEqual([entry["id"] for entry in news.blocking_items(load_state())], [A_ID])

    def test_ack_without_ids_still_acknowledges_every_shown_post(self) -> None:
        with TempHome():
            blocking_state(A_ID, B_ID)
            with redirect_stdout(io.StringIO()):
                code = main(["ack-news", "--yes"])
            self.assertEqual(code, 0)
            self.assertFalse(load_state()["arch_news_blocking"])


class SnapPacHookHardeningTests(unittest.TestCase):
    SNAP_PAC_PRE = (
        "[Trigger]\nOperation = Upgrade\nOperation = Install\nOperation = Remove\nType = Package\nTarget = *\n\n"
        "[Action]\nDescription = Performing snapper pre snapshots...\nDepends = snap-pac\n"
        "When = PreTransaction\nExec = /usr/share/libalpm/scripts/snap-pac pre\nAbortOnFail\nNeedsTargets\n"
    )

    def _setup(self, env: TempHome) -> None:
        folder = env.root / "snapper-configs"
        folder.mkdir(exist_ok=True)
        (folder / "root").write_text('SUBVOLUME="/"\n', encoding="utf-8")

    def _hook(self, env: TempHome, body: str | None, folder: str = "usr-alpm-hooks", name: str = "05-snap-pac-pre.hook"):
        hooks = env.root / folder
        hooks.mkdir(exist_ok=True)
        path = hooks / name
        if body is None:
            path.symlink_to("/dev/null")
        else:
            path.write_text(body, encoding="utf-8")

    def _strategy(self) -> str:
        with mock.patch("osu.snapshot.which", lambda name: "/usr/bin/snapper" if name == "snapper" else None):
            return snapshot.detect_strategy()["strategy"]

    def test_wrapper_commands_are_not_snap_pac(self) -> None:
        for exec_line in (
            "/usr/bin/echo snap-pac pre",
            "/usr/bin/echo /usr/share/libalpm/scripts/snap-pac pre",
            "/bin/sh -c 'snap-pac pre'",
            "/usr/bin/env snap-pac pre",
            "snap-pac",
            "snap-pac post pre",
        ):
            with self.subTest(exec_line=exec_line), TempHome() as env:
                self._setup(env)
                body = self.SNAP_PAC_PRE.replace("/usr/share/libalpm/scripts/snap-pac pre", exec_line)
                self._hook(env, body)
                self.assertEqual(self._strategy(), "osu-managed")

    def test_bare_snap_pac_pre_still_counts(self) -> None:
        with TempHome() as env:
            self._setup(env)
            self._hook(env, self.SNAP_PAC_PRE.replace("/usr/share/libalpm/scripts/snap-pac pre", "snap-pac pre"))
            self.assertEqual(self._strategy(), "pacman-hook")

    def test_negated_target_is_not_every_upgrade(self) -> None:
        for extra in ("Target = !linux\n", "Target = !*\n"):
            with self.subTest(extra=extra), TempHome() as env:
                self._setup(env)
                self._hook(env, self.SNAP_PAC_PRE.replace("Target = *\n", "Target = *\n" + extra))
                self.assertEqual(self._strategy(), "osu-managed")

    def test_pacman_conf_hookdir_replaces_the_default_folder(self) -> None:
        with TempHome() as env:
            self._setup(env)
            custom = env.root / "custom-hooks"
            (env.root / "pacman.conf").write_text(
                f"[options]\nHookDir = {custom}\n\n[core]\nInclude = /etc/pacman.d/mirrorlist\n",
                encoding="utf-8",
            )
            self.assertEqual(snapshot.hook_dirs(), (env.root / "usr-alpm-hooks", custom))
            # The default folder is not read once HookDir is set.
            self._hook(env, self.SNAP_PAC_PRE, folder="alpm-hooks")
            self.assertEqual(self._strategy(), "osu-managed")
            self._hook(env, self.SNAP_PAC_PRE, folder="custom-hooks")
            self.assertEqual(self._strategy(), "pacman-hook")

    def test_hookdir_mask_overrides_the_packaged_hook(self) -> None:
        with TempHome() as env:
            self._setup(env)
            custom = env.root / "custom-hooks"
            (env.root / "pacman.conf").write_text(f"[options]\nHookDir = {custom}\n", encoding="utf-8")
            self._hook(env, self.SNAP_PAC_PRE)
            self.assertEqual(self._strategy(), "pacman-hook")
            self._hook(env, None, folder="custom-hooks")
            self.assertEqual(self._strategy(), "osu-managed")

    def test_later_hookdir_wins_and_other_sections_are_ignored(self) -> None:
        with TempHome() as env:
            first, second = env.root / "first", env.root / "second"
            (env.root / "pacman.conf").write_text(
                f"[options]\nHookDir = {first}\n#HookDir = /nope\nHookDir = {second}\n[extra]\nHookDir = /elsewhere\n",
                encoding="utf-8",
            )
            self.assertEqual(snapshot.hook_dirs(), (env.root / "usr-alpm-hooks", first, second))
            self._setup(env)
            self._hook(env, self.SNAP_PAC_PRE, folder="first")
            self._hook(env, "[Action]\nWhen = PostTransaction\nExec = /bin/true\n", folder="second")
            self.assertEqual(self._strategy(), "osu-managed")

    def test_without_pacman_conf_the_default_folder_is_used(self) -> None:
        with TempHome() as env:
            self.assertEqual(snapshot.hook_dirs(), (env.root / "usr-alpm-hooks", env.root / "alpm-hooks"))


class CheckCommandConstantTests(unittest.TestCase):
    def test_check_commands_come_from_constants_not_the_environment(self) -> None:
        overrides = {
            "OSU_CHECKUPDATES": "/bin/false",
            "OSU_AUR_CHECK": "/bin/false",
            "OSU_MISE_CHECK": "/bin/false",
            "OSU_FLATPAK_CHECK": "/bin/false",
            "OSU_SNAP_CHECK": "/bin/false",
            "OSU_FIRMWARE_CHECK": "/bin/false",
            "OSU_ORPHAN_CHECK": "/bin/false",
        }
        with TempHome() as env, mock.patch.dict(os.environ, overrides):
            seen: list[list[str]] = []

            def runner(argv, **_kwargs):
                seen.append(list(argv))
                return Result(list(argv), 0, "", "")

            for name in ("checkupdates", "aur", "mise", "flatpak", "snap", "firmware", "orphans"):
                env.use_check(name, script(env.root / name, "exit 0\n"))
            check.check_system(runner)
            check.check_aur(runner)
            check.check_mise(runner)
            check.check_flatpak(runner)
            check.check_snap(runner)
            check.check_firmware(runner)
            check.check_orphans(runner)
            self.assertEqual(
                seen,
                [[str(env.root / name)] for name in ("checkupdates", "aur", "mise", "flatpak", "snap", "firmware", "orphans")],
            )

    def test_missing_tools_are_skipped(self) -> None:
        with TempHome():
            runner = mock.Mock()
            self.assertEqual(check.check_aur(runner), [])
            self.assertEqual(check.check_flatpak(runner), [])
            self.assertEqual(check.check_system(runner)[0], [])
            runner.assert_not_called()

    def test_production_defaults_are_the_real_tools(self) -> None:
        self.assertEqual(check.CHECKUPDATES_ARGV, ("checkupdates", "--nocolor"))
        self.assertEqual(check.AUR_HELPERS, (("yay", "-Qua"), ("paru", "-Qua")))
        self.assertEqual(check.ORPHAN_ARGV, ("pacman", "-Qdtq"))


class ExecutableValidationTests(unittest.TestCase):
    BAD = (
        "/opt/my osu/omarchy-safe-update",
        "/opt/osu/omarchy-safe-update\t",
        '/opt/"osu"/omarchy-safe-update',
        "/opt/'osu'/omarchy-safe-update",
        "/opt/osu\\x/omarchy-safe-update",
        "/opt/%h/omarchy-safe-update",
        "/opt/osu;/omarchy-safe-update",
        "@/opt/osu/omarchy-safe-update",
        "-/opt/osu/omarchy-safe-update",
        "+/opt/osu/omarchy-safe-update",
        "!/opt/osu/omarchy-safe-update",
        "!!/opt/osu/omarchy-safe-update",
        ":/opt/osu/omarchy-safe-update",
        "/opt/osu/omarchy-safe-update\u00a0",
    )

    def test_unsafe_executables_never_reach_execstart(self) -> None:
        with TempHome():
            for bad in self.BAD:
                with self.subTest(bad=bad), mock.patch.dict(os.environ, {"OSU_EXECUTABLE": bad}):
                    self.assertNotEqual(timer.executable(), bad)
                    service = timer.render_units(load())[timer.SERVICE]
                    self.assertNotIn(bad, service)

    def test_unsafe_rendered_path_is_refused(self) -> None:
        with TempHome():
            for bad in self.BAD:
                with self.subTest(bad=bad), mock.patch("osu.timer.executable", return_value=bad):
                    with self.assertRaises(ValueError):
                        timer.render_units(load())

    def test_plain_absolute_path_is_kept(self) -> None:
        with TempHome(), mock.patch.dict(os.environ, {"OSU_EXECUTABLE": "/opt/osu-1.1/bin/omarchy-safe-update"}):
            service = timer.render_units(load())[timer.SERVICE]
            self.assertIn("ExecStart=/opt/osu-1.1/bin/omarchy-safe-update tick --scheduled", service)


class ResidualOutputSanitizingTests(unittest.TestCase):
    HOSTILE = "evil \x1b]0;pwned\x07\x1b[2J\r\nfake \u202e"

    def _assert_clean(self, text: str) -> None:
        self.assertNotRegex(text, UNSAFE)
        self.assertNotIn("\nfake", text)

    def test_approve_prints_sanitized_package_lines(self) -> None:
        with TempHome() as env:
            Updatable(env)
            check_now(load(), dry_run=True, runner=PACMAN_IDLE)
            state = load_state()
            state["packages"] = ["foo 1 -> 2 " + self.HOSTILE]
            save_state(state)
            _state, out = silent(approve, quiet_cfg(), confirmer=lambda _text: False, runner=PACMAN_IDLE)
            self.assertIn("foo 1 -> 2 evil", out)
            self._assert_clean(out)

    def test_approve_prints_sanitized_detail_when_nothing_to_approve(self) -> None:
        with TempHome():
            state = load_state()
            state.update({"checked": True, "phase": "installing", "detail": self.HOSTILE})
            save_state(state)
            with mock.patch("osu.flow._interrupted", return_value=False), mock.patch(
                "osu.recovery.detect", return_value={"detected": False}
            ):
                state = load_state()
                state["recovery"] = {"detected": False}
                save_state(state)
                _state, out = silent(approve, quiet_cfg(), assume_yes=True, runner=PACMAN_IDLE)
            self._assert_clean(out)

    def test_menu_check_now_is_sanitized(self) -> None:
        hostile_state = {"label": self.HOSTILE, "detail": self.HOSTILE, "phase": "ready"}
        answers = iter(["1", "4"])
        with TempHome(), mock.patch("osu.flow.check_now", return_value=hostile_state), mock.patch(
            "osu.menu.show_status"
        ):
            out = io.StringIO()
            with redirect_stdout(out):
                menu.run_menu(input_fn=lambda _prompt: next(answers))
            self._assert_clean(out.getvalue())
            self.assertIn("evil", out.getvalue())

    def test_health_check_names_must_be_plain_short_text(self) -> None:
        with TempHome():
            for bad in ("svc\x1b[2J", "svc\nname", "svc\u202e", "svc\u2066", "x" * 129, 7):
                with self.subTest(bad=bad):
                    cfg = load()
                    cfg["health"]["checks"] = [{"type": "port", "port": 8080, "name": bad}]
                    with self.assertRaises(ConfigError):
                        config.validate(cfg)
            cfg = load()
            cfg["health"]["checks"] = [
                {"type": "port", "port": 8080, "name": "Local web app"},
                {"type": "url", "url": "http://127.0.0.1:8080/health"},
            ]
            checks = config.validate(cfg)["health"]["checks"]
            self.assertEqual(checks[0]["name"], "Local web app")
            self.assertEqual(checks[1]["name"], "http://127.0.0.1:8080/health")


class NewsFeedHardeningTests(unittest.TestCase):
    def test_link_is_checked_as_raw_text_not_cleaned_text(self) -> None:
        raw = feed(
            "<item><title>t</title><link>https://archlinux.org/news/a&amp;lt;b</link>"
            "<pubDate>Mon, 28 Dec 2026 10:00:00 +0000</pubDate></item>",
            "<item><title>u</title><link>\n  https://archlinux.org/news/ok/\n</link>"
            "<pubDate>Mon, 28 Dec 2026 10:00:00 +0000</pubDate></item>",
            "<item><title>v</title><link>https://archlinux.org/news/&lt;b&gt;x&lt;/b&gt;</link>"
            "<pubDate>Mon, 28 Dec 2026 10:00:00 +0000</pubDate></item>",
            "<item><title>w</title><link>https://archlinux.org/news/\u202egood</link>"
            "<pubDate>Mon, 28 Dec 2026 10:00:00 +0000</pubDate></item>",
        )
        items = news.parse_feed(raw)
        # Not unescaped into "a<b": the link stays exactly as the feed sent it.
        self.assertEqual(items[0]["link"], "https://archlinux.org/news/a&lt;b")
        self.assertEqual(items[1]["link"], "https://archlinux.org/news/ok/")
        # Not tag-stripped into another address.
        self.assertNotEqual(items[2]["link"], "https://archlinux.org/news/ x")
        self.assertEqual(items[3]["link"], "")

    def test_intervention_post_past_the_first_ten_items_still_blocks(self) -> None:
        ordinary = [
            item(f"tag:archlinux.org,2026-12-29:/news/n{index:02d}/", "Tue, 29 Dec 2026 10:00:00 +0000", f"Post {index}")
            for index in range(12)
        ]
        old_post = item(A_ID, "Mon, 28 Dec 2026 10:00:00 +0000", "a requires manual intervention")
        result = news.gate(
            last_update=datetime(2026, 12, 1, tzinfo=timezone.utc),
            acknowledged=set(),
            fetcher=lambda _url: feed(*ordinary, old_post),
            now=NOW,
        )
        self.assertTrue(result["arch_news_blocking"])
        self.assertIn(A_ID, [entry["id"] for entry in news.blocking_items(result)])
        self.assertEqual(len(result["arch_news_items"]), news.KEEP_ITEMS + 1)

    def test_old_intervention_post_outside_the_window_does_not_block(self) -> None:
        ordinary = [
            item(f"tag:archlinux.org,2026-12-29:/news/n{index:02d}/", "Tue, 29 Dec 2026 10:00:00 +0000", f"Post {index}")
            for index in range(12)
        ]
        old_post = item(A_ID, "Mon, 01 Jun 2026 10:00:00 +0000", "a requires manual intervention")
        result = news.gate(last_update=None, acknowledged=set(), fetcher=lambda _url: feed(*ordinary, old_post), now=NOW)
        self.assertFalse(result["arch_news_blocking"])
        self.assertEqual(len(result["arch_news_items"]), news.KEEP_ITEMS)


class RecoveryAndCancelTests(unittest.TestCase):
    def test_pgrep_is_called_by_absolute_path(self) -> None:
        runner = mock.Mock(return_value=Result(["/usr/bin/pgrep"], 1, "", ""))
        self.assertFalse(recovery.pacman_running(runner))
        self.assertEqual(runner.call_args.args[0], ["/usr/bin/pgrep", "-x", "pacman"])

    def _install_events(self, env: TempHome, strategy: str, cancel_after_snapshot: bool = False):
        update = Updatable(env)
        check_now(load(), dry_run=True, runner=PACMAN_IDLE)
        events: list[str] = []
        real_cancel, real_set = flow._cancel_requested, flow._set

        def cancel_requested() -> bool:
            events.append("cancel")
            return (cancel_after_snapshot and "snapshot" in events) or real_cancel()

        def set_phase(state, **fields):
            if "phase" in fields:
                events.append(f"set:{fields['phase']}")
            return real_set(state, **fields)

        def created():
            events.append("snapshot")
            return True, "Took snapshot 9."

        plan = {"strategy": strategy, "ok": True, "detail": strategy}
        with mock.patch("osu.snapshot.detect_strategy", return_value=plan), mock.patch(
            "osu.flow._cancel_requested", side_effect=cancel_requested
        ), mock.patch("osu.flow._set", side_effect=set_phase), mock.patch(
            "osu.snapshot.create_snapshot", side_effect=created
        ):
            state, _out = silent(approve, quiet_cfg(snapshot=True), assume_yes=True, runner=PACMAN_IDLE)
        return update, state, events

    def test_cancel_is_rechecked_right_before_installing_on_every_path(self) -> None:
        for strategy in ("pacman-hook", "osu-managed"):
            with self.subTest(strategy=strategy), TempHome() as env:
                update, _state, events = self._install_events(env, strategy)
                self.assertTrue(update.log.exists())
                installing = events.index("set:installing")
                self.assertEqual(events[installing - 1], "cancel")
                if strategy == "osu-managed":
                    self.assertLess(events.index("snapshot"), installing - 1)

    def test_cancel_after_the_snapshot_never_reaches_installing(self) -> None:
        with TempHome() as env:
            update, state, events = self._install_events(env, "osu-managed", cancel_after_snapshot=True)
            self.assertFalse(update.log.exists())
            self.assertIn("Cancelled", state["detail"])
            self.assertNotIn("set:installing", events)
            self.assertNotIn("install_start", history_file().read_text(encoding="utf-8"))


class ValidatorHardeningTests(unittest.TestCase):
    def test_bool_is_not_a_port(self) -> None:
        self.assertFalse(valid_port(True))
        self.assertFalse(valid_port(False))
        self.assertTrue(valid_port(1))
        with TempHome():
            cfg = load()
            cfg["health"]["checks"] = [{"type": "port", "port": True}]
            with self.assertRaises(ConfigError):
                config.validate(cfg)

    def test_empty_userinfo_is_refused(self) -> None:
        for url in ("https://@archlinux.org/", "https://:@archlinux.org/", "https://user:@archlinux.org/", "https://:pw@archlinux.org/"):
            with self.subTest(url=url):
                self.assertFalse(valid_http_url(url))
                handler = news._SameHostHTTPSRedirect("archlinux.org")
                with self.assertRaises(news.FeedError):
                    handler.redirect_request(news.Request("https://archlinux.org/feeds/news/"), None, 302, "Found", {}, url)
        self.assertTrue(valid_http_url("https://archlinux.org/news/"))


class HistoryReadTests(unittest.TestCase):
    def test_history_through_a_symlink_is_refused(self) -> None:
        with TempHome() as env:
            secret = env.root / "secret.txt"
            secret.write_text("TOP SECRET\n", encoding="utf-8")
            path = history_file()
            path.parent.mkdir(parents=True, exist_ok=True)
            path.symlink_to(secret)
            out, err = io.StringIO(), io.StringIO()
            with redirect_stdout(out), mock.patch("sys.stderr", err):
                code = main(["history"])
            self.assertEqual(code, 1)
            self.assertNotIn("TOP SECRET", out.getvalue())
            self.assertIn("symlink", err.getvalue())

    def test_history_fifo_is_refused_without_blocking(self) -> None:
        with TempHome():
            path = history_file()
            path.parent.mkdir(parents=True, exist_ok=True)
            os.mkfifo(path)
            with redirect_stdout(io.StringIO()), mock.patch("sys.stderr", io.StringIO()):
                self.assertEqual(main(["history"]), 1)

    def test_history_is_printed_sanitized(self) -> None:
        with TempHome():
            path = history_file()
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text('{"event": "check"}\n{"event": "x\x1b[2J\u202e"}\n', encoding="utf-8")
            out = io.StringIO()
            with redirect_stdout(out):
                self.assertEqual(main(["history"]), 0)
            self.assertIn('{"event": "check"}', out.getvalue())
            self.assertNotRegex(out.getvalue(), UNSAFE)

    def test_missing_history(self) -> None:
        with TempHome():
            out = io.StringIO()
            with redirect_stdout(out):
                self.assertEqual(main(["history"]), 0)
            self.assertIn("No history yet", out.getvalue())


if __name__ == "__main__":
    unittest.main()
