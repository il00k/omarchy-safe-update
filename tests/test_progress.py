from __future__ import annotations

import os
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "lib"))
sys.path.insert(0, str(ROOT / "tests"))

from helpers import TempHome
from osu.flow import check_now
from osu.progress import feed_line, idle_progress, load_progress, start_activity
from osu.runner import Result, run_streaming

PACMAN_DOWNLOAD = """
:: Retrieving packages...
 linux-6.12.8.arch1-1-x86_64 downloading...
 foo-1.2-1-any downloading...
 linux-6.12.8.arch1-1-x86_64  142.3 MiB  12.1 MiB/s 00:08 [#####################-]  98%
 foo-1.2-1-any  12.0 KiB  1.0 MiB/s 00:00 [######################] 100%
error: failed retrieving file 'bar-1.0-1-x86_64.pkg.tar.zst'
"""

PACMAN_INSTALL = """
:: Processing package changes...
(1/2) upgrading linux
(2/2) upgrading foo
"""


class ProgressTests(unittest.TestCase):
    def test_notify_idle_says_not_downloading(self) -> None:
        idle = idle_progress(mode="notify")
        self.assertEqual(idle["label"], "Not downloading")
        self.assertFalse(idle["progress_known"])
        self.assertEqual(idle["items"], [])

    def test_pacman_download_fixture_records_real_states(self) -> None:
        with TempHome():
            start_activity("downloading", "Downloading", ["linux", "foo", "bar"])
            for line in PACMAN_DOWNLOAD.splitlines():
                feed_line(line)
            progress = load_progress()
            by_name = {item["name"]: item for item in progress["items"]}
            self.assertEqual(by_name["linux"]["size"], "142.3 MiB")
            self.assertEqual(by_name["linux"]["percent"], 98)
            self.assertEqual(by_name["foo"]["state"], "done")
            self.assertEqual(by_name["foo"]["size"], "12.0 KiB")
            self.assertEqual(by_name["bar"]["state"], "failed")
            self.assertTrue(progress["progress_known"])

    def test_pacman_install_fixture_uses_step_counts(self) -> None:
        with TempHome():
            start_activity("installing", "Installing", ["linux", "foo"])
            for line in PACMAN_INSTALL.splitlines():
                feed_line(line)
            progress = load_progress()
            self.assertEqual(progress["activity"], "installing")
            self.assertEqual(progress["total"], 2)
            self.assertEqual(progress["completed"], 1)
            self.assertTrue(progress["progress_known"])
            states = {item["name"]: item["state"] for item in progress["items"]}
            self.assertEqual(states["linux"], "done")
            self.assertEqual(states["foo"], "installing")

    def test_notify_check_leaves_not_downloading(self) -> None:
        with TempHome() as env:
            checker = env.root / "checkupdates"
            checker.write_text("#!/bin/sh\necho 'foo 1 -> 2'\n", encoding="utf-8")
            checker.chmod(0o755)
            os.environ["OSU_CHECKUPDATES"] = str(checker)

            def runner(argv, timeout=60, **kwargs):
                if argv[0] == str(checker) or argv[0].endswith("checkupdates"):
                    return Result(list(argv), 0, "foo 1 -> 2\n", "")
                return Result(list(argv), 0, "", "")

            from osu.config import load

            check_now(load(), runner=runner)
            progress = load_progress()
            self.assertEqual(progress["label"], "Not downloading")
            self.assertEqual(progress["activity"], "not_downloading")
            from osu.progress import note_check_step, start_activity

            start_activity("checking", "Checking…")
            note_check_step("System packages", done=False)
            checking = load_progress()
            self.assertEqual(checking["items"][0]["state"], "pending")
            self.assertNotEqual(checking["items"][0]["state"], "downloading")

    def test_notify_check_tracks_every_step(self) -> None:
        with TempHome() as env:
            checker = env.root / "checkupdates"
            checker.write_text("#!/bin/sh\necho 'foo 1 -> 2'\n", encoding="utf-8")
            checker.chmod(0o755)
            os.environ["OSU_CHECKUPDATES"] = str(checker)

            def runner(argv, timeout=60, **kwargs):
                if argv[0] == str(checker) or argv[0].endswith("checkupdates"):
                    return Result(list(argv), 0, "foo 1 -> 2\n", "")
                return Result(list(argv), 0, "", "")

            from osu.check import collect
            from osu.config import load
            from osu.progress import start_activity

            start_activity("checking", "Checking…")
            collect(load(), runner)
            # collect finishes by marking every step done; idle is written later by check_now.
            progress = load_progress()
            names = [item["name"] for item in progress["items"]]
            self.assertEqual(
                names,
                [
                    "System packages",
                    "AUR packages",
                    "Dev tools",
                    "Flatpak",
                    "Snap",
                    "Firmware",
                    "Plugins",
                    "Themes",
                    "Orphan packages",
                    "Arch news",
                ],
            )
            self.assertTrue(all(item["state"] == "done" for item in progress["items"]))
            self.assertEqual(progress["completed"], progress["total"])
            self.assertEqual(progress["total"], 10)
            self.assertFalse(any(item["state"] == "downloading" for item in progress["items"]))

    def test_checkupdates_line_matches_later_pacman_name(self) -> None:
        with TempHome():
            start_activity("downloading", "Downloading", ["foo 1 -> 2"])
            feed_line("foo-1.2-1-any downloading...\n")
            progress = load_progress()
            self.assertEqual(len(progress["items"]), 1)
            self.assertEqual(progress["items"][0]["name"], "foo")
            self.assertEqual(progress["items"][0]["state"], "downloading")

    def test_prefix_does_not_steal_a_longer_package_name(self) -> None:
        with TempHome():
            start_activity("downloading", "Downloading", ["python", "python-requests"])
            feed_line("python-requests-2.32.0-1-any downloading...\n")
            progress = load_progress()
            by_name = {item["name"]: item for item in progress["items"]}
            self.assertEqual(by_name["python"]["state"], "queued")
            self.assertEqual(by_name["python-requests"]["state"], "downloading")

    def test_missing_progress_uses_the_current_mode(self) -> None:
        with TempHome():
            progress = load_progress(mode="download")
            self.assertEqual(progress["label"], "Idle")
            self.assertEqual(progress["activity"], "idle")

    def test_passthrough_restores_terminal_after_stdin_eof(self) -> None:
        script = r'''
import os, pty, sys, termios
from unittest import mock
sys.path.insert(0, sys.argv[1])
from osu.runner import run_passthrough
master, slave = pty.openpty()
os.dup2(slave, 0)
before = termios.tcgetattr(0)
real_read = os.read

def fake_read(fd, n):
    if fd == 0:
        raise OSError("pty read failed")
    return real_read(fd, n)

os.write(master, b"x")
with mock.patch("osu.runner.os.read", side_effect=fake_read):
    code = run_passthrough([sys.executable, "-c", "import time; time.sleep(0.3)"], on_line=lambda _line: None)
after = termios.tcgetattr(0)
ok = before == after and (after[3] & termios.ICANON) and code == 0
raise SystemExit(0 if ok else 1)
'''
        result = __import__("subprocess").run(
            [sys.executable, "-c", script, str(ROOT / "lib")],
            capture_output=True,
            text=True,
            timeout=5,
        )
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_passthrough_stops_watching_closed_stdin(self) -> None:
        script = (
            "import sys\n"
            "sys.path.insert(0, %r)\n"
            "from osu.runner import run_passthrough\n"
            "code = run_passthrough([sys.executable, '-c', 'import time; time.sleep(0.3)'], on_line=lambda _line: None)\n"
            "raise SystemExit(code)\n"
        ) % str(ROOT / "lib")
        started = __import__("time").monotonic()
        result = __import__("subprocess").run(
            [sys.executable, "-c", script],
            stdin=__import__("subprocess").DEVNULL,
            capture_output=True,
            text=True,
            timeout=5,
        )
        elapsed = __import__("time").monotonic() - started
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertLess(elapsed, 3)

    def test_streaming_timeout_stops_a_hung_command(self) -> None:
        started = __import__("time").monotonic()
        result = run_streaming(
            [sys.executable, "-c", "import time; time.sleep(5)"],
            lambda _line: None,
            timeout=0.4,
        )
        elapsed = __import__("time").monotonic() - started
        self.assertTrue(result.timed_out)
        self.assertEqual(result.returncode, 124)
        self.assertLess(elapsed, 3)

    def test_letter_version_matches_queued_package(self) -> None:
        with TempHome():
            start_activity("downloading", "Downloading", ["foo"])
            feed_line("foo-r1234.abc-1-any downloading...\n")
            progress = load_progress()
            self.assertEqual(len(progress["items"]), 1)
            self.assertEqual(progress["items"][0]["name"], "foo")
            self.assertEqual(progress["items"][0]["state"], "downloading")

    def test_install_step_matches_package_after_download_name(self) -> None:
        with TempHome():
            start_activity("installing", "Installing", ["linux"])
            feed_line("linux-6.12.8.arch1-1-x86_64 downloading...\n")
            feed_line("(1/1) upgrading linux\n")
            progress = load_progress()
            self.assertEqual(len(progress["items"]), 1)
            self.assertEqual(progress["items"][0]["name"], "linux")
            self.assertEqual(progress["items"][0]["state"], "installing")

    def test_terminal_progress_line_is_parsed(self) -> None:
        with TempHome():
            start_activity("downloading", "Downloading", ["foo"])
            feed_line("\x1b[32mfoo-1.2-1-any  12.0 KiB  1.0 MiB/s 00:00 [######################] 100%\x1b[0m\r")
            progress = load_progress()
            self.assertEqual(progress["items"][0]["state"], "done")
            self.assertEqual(progress["items"][0]["size"], "12.0 KiB")


if __name__ == "__main__":
    unittest.main()
