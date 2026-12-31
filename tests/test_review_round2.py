"""Regression tests for the Grok Build and Gemini review findings on eed6ecc."""

from __future__ import annotations

import fcntl
import io
import os
import sys
import threading
import time
import unittest
from contextlib import redirect_stdout
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "lib"))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from helpers import TempHome
from osu import flow, news, snapshot, state as state_mod
from osu.config import load
from osu.flow import approve, check_now
from osu.runner import Result, run
from osu.state import iso, load_state, save_state


def runner_for(responses):
    def runner(argv, timeout=60, **_kwargs):
        for size in range(len(argv), 0, -1):
            hit = responses.get(tuple(argv[:size]))
            if hit is not None:
                return Result(list(argv), hit[0], hit[1], "")
        return run(argv, timeout=timeout)

    return runner


PACMAN_IDLE = runner_for({("/usr/bin/pgrep", "-x", "pacman"): (1, "")})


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


def feed(*items: str) -> bytes:
    return (
        '<?xml version="1.0" encoding="utf-8"?><rss version="2.0"><channel><title>Arch</title>'
        + "".join(items)
        + "</channel></rss>"
    ).encode()


def item(guid: str, description: str) -> str:
    stamp = (datetime.now(timezone.utc) - timedelta(minutes=5)).strftime("%a, %d %b %Y %H:%M:%S +0000")
    return (
        f"<item><title>{guid}</title><link>https://archlinux.org/news/{guid}/</link>"
        f"<guid>{guid}</guid><pubDate>{stamp}</pubDate><description>{description}</description></item>"
    )


BLOCKING = feed(item("late", "requires manual intervention"))
QUIET = feed()


def offline(_url: str) -> bytes:
    raise news.FeedError("no network")


def sequence(*answers):
    """A news fetcher that gives each answer in turn, then repeats the last."""
    calls = []

    def fetch(url):
        calls.append(url)
        answer = answers[min(len(calls), len(answers)) - 1]
        if callable(answer):
            return answer(url)
        return answer

    fetch.calls = calls
    return fetch


def snapper_ready(env: TempHome) -> None:
    folder = env.root / "snapper-configs"
    folder.mkdir(exist_ok=True)
    (folder / "root").write_text('SUBVOLUME="/"\n', encoding="utf-8")


def with_snapper():
    present = {snapshot.SNAPPER: snapshot.SNAPPER, "omarchy-snapshot": "/usr/bin/omarchy-snapshot"}
    return mock.patch("osu.snapshot.which", lambda name: present.get(name))


def lock_is_held() -> bool:
    fd = state_mod._open_lock()
    try:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        return True
    else:
        fcntl.flock(fd, fcntl.LOCK_UN)
        return False
    finally:
        os.close(fd)


class ApprovalLockTests(unittest.TestCase):
    """Finding 4: no lock gap after yes, cancel rechecked after the news fetch, pause wins."""

    def test_install_runs_inside_the_approval_lock(self) -> None:
        with TempHome() as env:
            updatable(env)
            check_now(quiet_cfg(), dry_run=True, runner=PACMAN_IDLE)
            seen = {}

            def fake_install(cfg, state, *, dry_run, runner):
                seen["locked"] = lock_is_held()
                return state

            with mock.patch("osu.flow._install", side_effect=fake_install):
                silent(approve, quiet_cfg(), assume_yes=True, runner=PACMAN_IDLE)
            self.assertTrue(seen["locked"])
            self.assertFalse(hasattr(flow, "continue_after_approval"))

    def test_lock_is_never_released_between_yes_and_install(self) -> None:
        with TempHome() as env:
            updatable(env)
            check_now(quiet_cfg(), dry_run=True, runner=PACMAN_IDLE)
            entered = []
            real_lock = flow.exclusive_lock

            def counting_lock(*args, **kwargs):
                entered.append(1)
                return real_lock(*args, **kwargs)

            with mock.patch("osu.flow.exclusive_lock", side_effect=counting_lock):
                silent(approve, quiet_cfg(), assume_yes=True, runner=PACMAN_IDLE)
            # One lock for the review, one for yes through the install.
            self.assertEqual(len(entered), 2)

    def test_cancel_during_the_post_prompt_news_fetch_stops(self) -> None:
        with TempHome() as env:
            log = updatable(env)
            check_now(quiet_cfg(), dry_run=True, runner=PACMAN_IDLE)

            def cancel_then_quiet(_url):
                flow.cancel_flag().write_text("1\n", encoding="utf-8")
                return QUIET

            env.news_fetcher = sequence(QUIET, cancel_then_quiet, QUIET)
            install = mock.Mock()
            with mock.patch("osu.flow._install", install):
                result, _out = silent(approve, quiet_cfg(), assume_yes=True, runner=PACMAN_IDLE)
            install.assert_not_called()
            self.assertFalse(log.exists())
            self.assertIn("Cancelled", result["detail"])
            self.assertFalse(load_state()["approved_at"])

    def test_paused_state_is_never_overwritten(self) -> None:
        with TempHome() as env:
            updatable(env)
            check_now(quiet_cfg(), dry_run=True, runner=PACMAN_IDLE)
            current = load_state()
            until = iso(datetime.now(timezone.utc) + timedelta(hours=2))
            current.update(phase="paused", label="Paused", paused_until=until, approved_at=iso(), retry_needed=True)
            save_state(current)
            for interactive in (False, True):
                with self.subTest(interactive=interactive), flow.exclusive_lock():
                    install = mock.Mock()
                    with mock.patch("osu.flow._install", install):
                        result, _out = silent(
                            flow._continue_waiting,
                            quiet_cfg(),
                            load_state(),
                            dry_run=True,
                            runner=PACMAN_IDLE,
                            interactive=interactive,
                        )
                    install.assert_not_called()
                    self.assertEqual(result["phase"], "paused")
                    self.assertEqual(load_state()["phase"], "paused")


class SnapperPathAndSnapshotClaimTests(unittest.TestCase):
    """Snapper by absolute path; a snapshot is claimed only once a new one is seen."""

    def test_snapshot_plan_asks_for_the_absolute_snapper(self) -> None:
        with TempHome() as env:
            snapper_ready(env)
            asked = []

            def which(name):
                asked.append(name)
                # A snapper on PATH that is not /usr/bin/snapper does not count.
                return "/home/user/bin/snapper" if name in {"snapper", "omarchy-snapshot"} else None

            with mock.patch("osu.snapshot.which", side_effect=which):
                plan = snapshot.snapshot_plan()
            self.assertEqual(plan["strategy"], "unavailable")
            self.assertFalse(plan["configured"])
            self.assertIn(snapshot.SNAPPER, asked)
            self.assertNotIn("snapper", asked)

    def _install(self, env: TempHome, fetcher, cancel_at_final=False, update_body=""):
        log = updatable(env)
        if update_body:
            script(env.omarchy_update, update_body + f"echo ran > {log}\n")
        snapper_ready(env)
        check_now(quiet_cfg(), dry_run=True, runner=PACMAN_IDLE)
        env.news_fetcher = fetcher
        claims = []
        real_set = flow._set

        def watching_set(state, **kwargs):
            claims.append((kwargs.get("phase"), bool(state.get("snapshot_taken"))))
            return real_set(state, **kwargs)

        real_cancel = flow._cancel_requested
        calls = {"n": 0}

        def cancel_requested():
            calls["n"] += 1
            # The last check before installing is the fourth cancel check.
            return (cancel_at_final and calls["n"] >= 4) or real_cancel()

        with with_snapper(), mock.patch("osu.flow._set", side_effect=watching_set), mock.patch(
            "osu.flow._cancel_requested", side_effect=cancel_requested
        ), flow.exclusive_lock():
            result, out = silent(flow._install, quiet_cfg(require_snapshot=True), load_state(), dry_run=False, runner=PACMAN_IDLE)
        return log, result, claims, out

    def test_late_news_block_stops_the_update(self) -> None:
        with TempHome() as env:
            log, result, _claims, _out = self._install(env, lambda _url: BLOCKING)
            self.assertFalse(log.exists())
            self.assertNotEqual(result.get("phase"), "installing")

    def test_final_cancel_stops_the_update(self) -> None:
        with TempHome() as env:
            log, result, _claims, _out = self._install(env, lambda _url: QUIET, cancel_at_final=True)
            self.assertFalse(log.exists())
            self.assertIn("Cancelled", result["detail"])

    def test_snapshot_is_claimed_only_after_omarchy_took_one(self) -> None:
        with TempHome() as env:
            store = env.root / "boot-store"
            store.mkdir()
            entries = store / "entries"
            entries.write_text("snapshot-4\tx.efi@snapshot-4\tSnapshot 4\n", encoding="utf-8")
            body = "echo 'Create system snapshot'\n" + f"printf 'snapshot-5\\tx.efi@snapshot-5\\tSnapshot 5\\n' >> {entries}\n"
            log, result, claims, _out = self._install(env, lambda _url: QUIET, update_body=body)
            self.assertTrue(log.exists())
            self.assertTrue(result["snapshot_taken"])
            self.assertEqual(result["snapshot_number"], 5)
            self.assertEqual(result["snapshot_strategy"], "omarchy")
            installing = [taken for phase, taken in claims if phase == "installing"]
            self.assertEqual(installing, [False])

    def test_no_new_snapshot_is_never_claimed(self) -> None:
        with TempHome() as env:
            snaps = env.root / "snapshots"
            (snaps / "3").mkdir(parents=True)
            log, result, _claims, _out = self._install(env, lambda _url: QUIET)
            self.assertTrue(log.exists())
            self.assertFalse(result["snapshot_taken"])
            self.assertEqual(result["snapshot_status"], "not_taken")
            self.assertIsNone(result["snapshot_number"])


class FakeResponse:
    def __init__(self, url: str, chunks: list[bytes], delay: float = 0.0) -> None:
        self.url = url
        self.chunks = list(chunks)
        self.delay = delay

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False

    def geturl(self) -> str:
        return self.url

    def read1(self, _size: int) -> bytes:
        if self.delay:
            time.sleep(self.delay)
        return self.chunks.pop(0) if self.chunks else b""


class FetchDeadlineTests(unittest.TestCase):
    """Finding 6: at most five redirect hops, and one deadline for the whole fetch."""

    def test_handler_caps_redirect_hops(self) -> None:
        self.assertEqual(news.MAX_REDIRECTS, 5)
        handler = news._SameHostHTTPSRedirect("archlinux.org")
        self.assertEqual(handler.max_redirections, 5)
        request = news.Request("https://archlinux.org/feeds/news/")
        for hop in range(5):
            handler.redirect_request(request, None, 302, "Found", {}, f"https://archlinux.org/feeds/news/{hop}")
        with self.assertRaises(news.FeedError) as caught:
            handler.redirect_request(request, None, 302, "Found", {}, "https://archlinux.org/feeds/news/6")
        self.assertIn("too many", str(caught.exception))

    def test_redirect_after_the_deadline_is_refused(self) -> None:
        handler = news._SameHostHTTPSRedirect("archlinux.org", deadline=time.monotonic() - 1)
        request = news.Request("https://archlinux.org/feeds/news/")
        with self.assertRaises(news.FeedError):
            handler.redirect_request(request, None, 302, "Found", {}, "https://archlinux.org/feeds/news")

    def test_redirect_hop_gets_only_the_time_left(self) -> None:
        handler = news._SameHostHTTPSRedirect("archlinux.org", deadline=time.monotonic() + 3)
        request = news.Request("https://archlinux.org/feeds/news/")
        request.timeout = 10
        handler.redirect_request(request, None, 302, "Found", {}, "https://archlinux.org/feeds/news")
        self.assertLessEqual(request.timeout, 3)

    def _opener(self, response):
        opener = mock.Mock()
        opener.open.return_value = response
        return mock.patch("osu.news.build_opener", return_value=opener)

    def test_slow_drip_body_is_cut_off_at_the_deadline(self) -> None:
        # Every read answers well inside a socket timeout, but together they run long.
        response = FakeResponse(news.NEWS_URL, [b"x"] * 1000, delay=0.05)
        with self._opener(response):
            started = time.monotonic()
            with self.assertRaises(news.FeedError):
                news._fetch(news.NEWS_URL, time.monotonic() + 0.3)
        self.assertLess(time.monotonic() - started, 2)

    def test_fast_feed_is_read_whole_and_capped(self) -> None:
        with self._opener(FakeResponse(news.NEWS_URL, [b"<rss>", b"</rss>"])):
            self.assertEqual(news._fetch(news.NEWS_URL, time.monotonic() + 10), b"<rss></rss>")
        big = [b"x" * news.READ_CHUNK] * (news.MAX_BYTES // news.READ_CHUNK + 2)
        with self._opener(FakeResponse(news.NEWS_URL, big)):
            with self.assertRaises(news.FeedError):
                news._fetch(news.NEWS_URL, time.monotonic() + 10)

    def test_opener_gets_the_deadline_aware_handler(self) -> None:
        deadline = time.monotonic() + news.TIMEOUT
        with mock.patch("osu.news.build_opener") as build:
            build.return_value.open.return_value = FakeResponse(news.NEWS_URL, [b"<rss/>"])
            news._fetch(news.NEWS_URL, deadline)
        handler = build.call_args.args[0]
        self.assertIsInstance(handler, news._SameHostHTTPSRedirect)
        self.assertEqual(handler.deadline, deadline)
        self.assertLessEqual(build.return_value.open.call_args.kwargs["timeout"], news.TIMEOUT)

    def _child(self, code: str):
        return mock.patch("osu.news._child_argv", return_value=[sys.executable, "-I", "-c", code])

    def test_hung_fetch_is_killed_at_the_deadline_and_leaves_no_thread(self) -> None:
        # A hung DNS lookup ignores socket timeouts; the child process is killed instead.
        threads = threading.active_count()
        with self._child("import time; time.sleep(30)"):
            started = time.monotonic()
            with self.assertRaises(news.FeedError) as caught:
                news.fetch_feed(news.NEWS_URL, timeout=0.5)
        self.assertLess(time.monotonic() - started, 5)
        self.assertIn("did not answer", str(caught.exception))
        self.assertEqual(threading.active_count(), threads)

    def test_child_result_is_decoded_and_checked(self) -> None:
        with self._child("import base64; print(base64.b64encode(b'<rss/>').decode())"):
            self.assertEqual(news.fetch_feed(news.NEWS_URL), b"<rss/>")
        with self._child("import sys; sys.stderr.write('boom \\x1b[31m'); sys.exit(3)"):
            with self.assertRaises(news.FeedError) as caught:
                news.fetch_feed(news.NEWS_URL)
        self.assertIn("boom", str(caught.exception))
        self.assertNotIn("\x1b", str(caught.exception))
        with self._child("print('not base64!')"):
            with self.assertRaises(news.FeedError):
                news.fetch_feed(news.NEWS_URL)

    def test_child_argv_is_isolated_and_constant(self) -> None:
        argv = news._child_argv(news.NEWS_URL, 10)
        self.assertEqual(argv[:4], [sys.executable, "-I", "-c", news.CHILD_CODE])
        self.assertEqual(argv[4:], [news.LIB_DIR, news.NEWS_URL, "10.0"])

    def test_child_main_writes_base64_or_a_feed_error(self) -> None:
        with mock.patch("osu.news._fetch", return_value=b"<rss/>"), redirect_stdout(io.StringIO()) as out:
            self.assertEqual(news._child_main([news.NEWS_URL, "5"]), 0)
        self.assertEqual(out.getvalue(), "PHJzcy8+")
        with mock.patch("sys.stderr", io.StringIO()) as err:
            self.assertEqual(news._child_main(["http://archlinux.org/", "5"]), news.CHILD_FEED_ERROR)
            self.assertEqual(news._child_main([]), news.CHILD_FEED_ERROR)
        self.assertIn("https", err.getvalue())

    def test_broken_http_response_is_a_feed_error(self) -> None:
        # Gemini review (Low): IncompleteRead is an HTTPException, not an OSError.
        import http.client

        response = FakeResponse(news.NEWS_URL, [])
        response.read1 = mock.Mock(side_effect=http.client.IncompleteRead(b"x", 10))
        with self._opener(response):
            with self.assertRaises(news.FeedError):
                news._fetch(news.NEWS_URL, time.monotonic() + 10)
        with mock.patch("osu.news._fetch", side_effect=RuntimeError("secret\x1b")), mock.patch(
            "sys.stderr", io.StringIO()
        ) as err:
            self.assertEqual(news._child_main([news.NEWS_URL, "5"]), news.CHILD_FEED_ERROR)
        self.assertEqual(err.getvalue(), "the news fetch failed unexpectedly (RuntimeError)")

    def test_real_child_fetches_through_the_same_code(self) -> None:
        # The real child, run against a URL that fails validation inside it.
        argv = news._child_argv("https://archlinux.org/feeds/news/", 5)
        argv[5] = "http://archlinux.org/"
        result = run(argv, timeout=20)
        self.assertEqual(result.returncode, news.CHILD_FEED_ERROR)
        self.assertIn("https", result.stderr)


class FakeRedirectFP:
    def __init__(self, payload: bytes, delay: float = 0.0) -> None:
        self.payload = payload
        self.delay = delay
        self.bytes_read = 0
        self.closed = False

    def read(self, n: int = -1) -> bytes:
        if self.delay:
            time.sleep(self.delay)
        if n is None or n < 0:
            data, self.payload = self.payload, b""
        else:
            data, self.payload = self.payload[:n], self.payload[n:]
        self.bytes_read += len(data)
        return data

    def read1(self, n: int = -1) -> bytes:
        return self.read(n)

    def close(self) -> None:
        self.closed = True


class RedirectBodyCapTests(unittest.TestCase):
    """Redirect bodies share the feed size cap, and the next hop gets the time left."""

    def _handler(self, deadline: float):
        handler = news._SameHostHTTPSRedirect("archlinux.org", deadline=deadline)
        handler.parent = mock.Mock()
        return handler

    def _redirect(self, handler, fp, code: int = 302):
        request = news.Request("https://archlinux.org/feeds/news/")
        request.timeout = 10
        return handler.http_error_302(
            request,
            fp,
            code,
            "Found",
            {"location": "https://archlinux.org/feeds/news/2"},
        )

    def test_oversized_redirect_body_fails_closed_without_opening_the_next_hop(self) -> None:
        handler = self._handler(time.monotonic() + 10)
        fp = FakeRedirectFP(b"x" * (news.MAX_BYTES + 50))
        with self.assertRaises(news.FeedError):
            self._redirect(handler, fp)
        handler.parent.open.assert_not_called()
        self.assertLessEqual(fp.bytes_read, news.MAX_BYTES + news.READ_CHUNK)
        self.assertTrue(fp.closed)

    def test_next_hop_timeout_is_the_time_left_after_the_redirect_body(self) -> None:
        handler = self._handler(time.monotonic() + 1.0)
        opened = {}

        def fake_open(_new, timeout=None):
            opened["timeout"] = timeout
            return FakeResponse(news.NEWS_URL, [b""])

        handler.parent.open.side_effect = fake_open
        fp = FakeRedirectFP(b"ok", delay=0.3)
        self._redirect(handler, fp)
        self.assertLess(opened["timeout"], 0.85)
        self.assertTrue(fp.closed)

    def test_http_301_uses_the_same_redirect_body_cap(self) -> None:
        handler = self._handler(time.monotonic() + 10)
        fp = FakeRedirectFP(b"x" * (news.MAX_BYTES + 50))
        with self.assertRaises(news.FeedError):
            handler.http_error_301(
                news.Request("https://archlinux.org/feeds/news/"),
                fp,
                301,
                "Moved",
                {"location": "https://archlinux.org/feeds/news/2"},
            )
        handler.parent.open.assert_not_called()


class LateNewsTests(unittest.TestCase):
    """Finding 7: a late offline recheck warns, and news blocks leave a consistent state."""

    def test_feed_going_offline_after_the_prompt_is_reported(self) -> None:
        with TempHome() as env:
            log = updatable(env)
            check_now(quiet_cfg(), dry_run=True, runner=PACMAN_IDLE)
            env.news_fetcher = sequence(QUIET, offline)
            before_prompt = {}

            def confirmer(_text):
                before_prompt["out"] = sys.stdout.getvalue()
                return True

            _result, out = silent(approve, quiet_cfg(), confirmer=confirmer, runner=PACMAN_IDLE)
            self.assertNotIn("WARNING", before_prompt["out"])
            after = out[len(before_prompt["out"]):]
            self.assertIn("WARNING: Arch news could not be checked", after)
            self.assertLess(after.index("WARNING"), after.index("Starting Omarchy's update"))
            self.assertTrue(log.exists())

    def test_feed_going_offline_right_before_install_is_reported(self) -> None:
        with TempHome() as env:
            updatable(env)
            check_now(quiet_cfg(), dry_run=True, runner=PACMAN_IDLE)
            env.news_fetcher = offline
            with flow.exclusive_lock():
                _result, out = silent(flow._install, quiet_cfg(), load_state(), dry_run=False, runner=PACMAN_IDLE)
            self.assertLess(out.index("WARNING: Arch news could not be checked"), out.index("Starting Omarchy's update"))

    def _waiting_with_approval(self, env: TempHome) -> None:
        check_now(quiet_cfg(), dry_run=True, runner=PACMAN_IDLE)
        current = load_state()
        current.update(phase="waiting", label="Waiting", approved_at=iso(), retry_needed=True, waiting_for=["on battery"])
        save_state(current)

    def _assert_consistent(self, result) -> None:
        saved = load_state()
        for view in (result, saved):
            self.assertFalse(view["approved_at"])
            self.assertFalse(view["retry_needed"])
            self.assertEqual(view["waiting_for"], [])
            self.assertNotEqual(view["phase"], "waiting")

    def test_news_block_before_the_prompt_clears_the_wait(self) -> None:
        with TempHome() as env:
            log = updatable(env)
            self._waiting_with_approval(env)
            env.news_fetcher = lambda _url: BLOCKING
            with mock.patch("osu.timer.sync_retry_timer") as sync:
                result, out = silent(approve, quiet_cfg(), assume_yes=True, runner=PACMAN_IDLE)
            self.assertIn("ack-news", out)
            self.assertFalse(log.exists())
            self._assert_consistent(result)
            # Saved through _set, so the retry timer is turned off too.
            self.assertFalse(sync.call_args.args[0])

    def test_news_block_after_the_prompt_clears_the_wait(self) -> None:
        with TempHome() as env:
            log = updatable(env)
            self._waiting_with_approval(env)
            env.news_fetcher = sequence(QUIET, BLOCKING)
            with mock.patch("osu.timer.sync_retry_timer") as sync:
                result, out = silent(approve, quiet_cfg(), assume_yes=True, runner=PACMAN_IDLE)
            self.assertIn("ack-news", out)
            self.assertFalse(log.exists())
            self._assert_consistent(result)
            self.assertFalse(sync.call_args.args[0])

    def test_news_block_from_ready_updates_status_fields(self) -> None:
        with TempHome() as env:
            log = updatable(env)
            check_now(quiet_cfg(), dry_run=True, runner=PACMAN_IDLE)
            self.assertEqual(load_state()["phase"], "ready")
            self.assertEqual(load_state()["color"], "blue")
            env.news_fetcher = lambda _url: BLOCKING
            result, _out = silent(approve, quiet_cfg(), assume_yes=True, runner=PACMAN_IDLE)
            self.assertFalse(log.exists())
            self._assert_consistent(result)
            self.assertEqual(result["phase"], "ready")
            self.assertEqual(result["color"], "orange")
            self.assertIn("manual intervention", result["detail"].lower())
            self.assertTrue(result["arch_news_blocking"])

    def test_news_block_keeps_a_failed_phase(self) -> None:
        with TempHome() as env:
            updatable(env)
            check_now(quiet_cfg(), dry_run=True, runner=PACMAN_IDLE)
            current = load_state()
            current.update(phase="failed", label="Failed", detail="omarchy update exited with status 3.")
            save_state(current)
            env.news_fetcher = lambda _url: BLOCKING
            result, _out = silent(approve, quiet_cfg(), assume_yes=True, runner=PACMAN_IDLE)
            self.assertEqual(result["phase"], "failed")
            self.assertFalse(load_state()["approved_at"])


if __name__ == "__main__":
    unittest.main()
