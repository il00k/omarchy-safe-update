"""Regressions for the six findings of the security review of 46f0566."""

from __future__ import annotations

import fcntl
import io
import json
import os
import subprocess
import sys
import tempfile
import time
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "lib"))
sys.path.insert(0, str(ROOT / "tests"))

from helpers import TempHome
from osu import flow, preflight, snapshot, updatelog
from osu.config import load
from osu.flow import approve, check_now
from osu.runner import Result, run
from osu.state import load_state, parse_iso, save_state

ALREADY = updatelog.ENGLISH["update.alreadyRunning"]


def _idle(argv, timeout=60, **_kwargs):
    if list(argv[:3]) == ["/usr/bin/pgrep", "-x", "pacman"]:
        return Result(list(argv), 1, "", "")
    return run(argv, timeout=timeout)


def _script(path: Path, body: str) -> Path:
    path.write_text("#!/bin/sh\n" + body, encoding="utf-8")
    path.chmod(0o755)
    return path


def _quiet_cfg():
    cfg = load()
    cfg["backup"]["require_snapshot"] = False
    cfg["health"].update({"network": False, "display": False, "shell": False, "audio": False, "failed_units": False})
    cfg["health"]["retry_seconds"] = 0
    cfg["wait"]["enabled"] = False
    return cfg


def _run_update(env: TempHome, body: str, lines: str = "foo 1 -> 2", before_approve=None):
    """Check, then approve one update whose omarchy update is the given shell body."""
    checker = _script(env.root / "checkupdates", "".join(f"echo '{line}'\n" for line in lines.split("\n")))
    env.use_check("checkupdates", str(checker))
    pacman = env.root / "pacman.log"
    pacman.write_text("", encoding="utf-8")
    env.omarchy_update = _script(
        env.root / "omarchy-update", f"LOG={env.root / 'omarchy-update.log'}\nPACMAN={pacman}\n{body}"
    )
    with redirect_stdout(io.StringIO()):
        check_now(load(), dry_run=True, runner=_idle)
    if before_approve is not None:
        state = load_state()
        before_approve(state)
        save_state(state)
    with redirect_stdout(io.StringIO()) as out:
        state = approve(_quiet_cfg(), assume_yes=True, runner=_idle)
    return state, out.getvalue()


# Omarchy prints its package step heading before pacman changes anything.
UPGRADED = 'echo "Update system packages"\necho "[2026] [ALPM] upgraded foo (1 -> 2)" >> "$PACMAN"\n'
CONFIGURED = {"strategy": "snapper", "configured": True, "detail": "Snapper is set up."}


class NewsCutoffOnFailureTests(unittest.TestCase):
    """Finding 1: a failed update never moves the news cutoff."""

    OLD = "2026-06-01T00:00:00+00:00"

    def _legacy(self, state) -> None:
        # Saved before the cutoff field existed: the cutoff is last_update_at.
        state.pop("arch_news_cutoff_at", None)
        state["last_update_at"] = self.OLD

    def test_a_failed_update_keeps_the_legacy_cutoff(self) -> None:
        with TempHome() as env:
            state, _out = _run_update(env, UPGRADED + "exit 1\n", before_approve=self._legacy)
            self.assertNotEqual(state["last_update_at"], self.OLD)
            self.assertEqual(state["arch_news_cutoff_at"], self.OLD)
            self.assertEqual(flow._news_since(state), parse_iso(self.OLD))
            self.assertEqual(flow._news_since(load_state()), parse_iso(self.OLD))

    def test_a_failed_update_keeps_an_explicit_cutoff(self) -> None:
        cutoff = "2026-05-01T00:00:00+00:00"

        def explicit(state) -> None:
            state["arch_news_cutoff_at"] = cutoff
            state["last_update_at"] = self.OLD

        with TempHome() as env:
            state, _out = _run_update(env, UPGRADED + "exit 1\n", before_approve=explicit)
            self.assertEqual(state["arch_news_cutoff_at"], cutoff)

    def test_a_successful_update_still_advances_the_cutoff(self) -> None:
        with TempHome() as env:
            state, _out = _run_update(env, UPGRADED + "exit 0\n", before_approve=self._legacy)
            self.assertIn("arch_news_cutoff_at", state)
            self.assertNotEqual(state["last_update_at"], self.OLD)


class AlreadyRunningTests(unittest.TestCase):
    """Finding 2a: only the exact lock refusal, and nothing else, means another update holds the lock."""

    def test_exact_terminal_line_without_a_transcript(self) -> None:
        for transcript in ("", None):
            with self.subTest(transcript=transcript):
                self.assertTrue(updatelog.analyze(transcript, "", ALREADY + "\n")["already_running"])
        # Colour codes and a CRLF are not text, so they do not break the match.
        self.assertTrue(updatelog.analyze("", "", "\x1b[33m" + ALREADY + "\x1b[0m\r\n")["already_running"])

    def test_the_lock_holders_pid_line_may_follow(self) -> None:
        terminal = ALREADY + "\nUpdate lock acquired by PID 4242.\n"
        self.assertTrue(updatelog.analyze(None, "", terminal)["already_running"])

    def test_any_other_terminal_output_means_the_run_went_further(self) -> None:
        # The transcript was unreadable, and a hook printed the bare sentence.
        for terminal in (
            ":: Starting full system upgrade...\n" + ALREADY + "\n",
            ALREADY + "\n:: Starting full system upgrade...\n",
            ALREADY + "\nUpdate lock acquired by PID x.\n",
        ):
            with self.subTest(terminal=terminal):
                self.assertFalse(updatelog.analyze(None, "", terminal)["already_running"])

    def test_omarchy_4_6_script_then_lock_refusal_is_recognised(self) -> None:
        # 4.6.x starts `script` before the lock, so a real typescript wraps the refusal.
        with tempfile.TemporaryDirectory() as tmp:
            log = Path(tmp) / "omarchy-update.log"
            before = updatelog.mark(log)
            command = f'echo "{ALREADY}"; echo "Update lock acquired by PID 4242."; exit 1'
            done = subprocess.run(
                ["script", "-qefc", command, str(log)], stdin=subprocess.DEVNULL, capture_output=True, text=True
            )
            self.assertEqual(done.returncode, 1)
            transcript = updatelog.read_since(log, before, owner=os.getuid(), truncated=True)
            self.assertTrue(transcript)
            found = updatelog.analyze(transcript, "[2026] [ALPM] upgraded other (1 -> 2)\n", done.stdout)
            self.assertTrue(found["already_running"])

    def test_a_translated_script_wrapper_is_still_recognised(self) -> None:
        transcript = (
            'Skript gestartet am 2026-12-31 [COMMAND="omarchy update -y" <not executed on terminal>]\n'
            f"{ALREADY}\r\n\nSkript beendet am 2026-12-31 [COMMAND_EXIT_CODE=\"1\"]\n"
        )
        self.assertTrue(updatelog.analyze(transcript, "", ALREADY + "\n")["already_running"])

    def test_a_wrapped_transcript_with_more_output_got_the_lock(self) -> None:
        for body in (
            f":: Starting full system upgrade...\n{ALREADY}\n",
            f"{ALREADY}\n:: Starting full system upgrade...\n",
        ):
            transcript = f'Script started on x [COMMAND="omarchy update"]\n{body}Script done on x [COMMAND_EXIT_CODE="1"]\n'
            with self.subTest(body=body):
                self.assertFalse(updatelog.analyze(transcript, "", ALREADY + "\n")["already_running"])

    def test_a_lock_taken_after_preflight_stops_before_omarchy_update(self) -> None:
        with TempHome() as env:
            ran = env.root / "ran"
            held = {"name": "omarchy_update_lock", "ok": False, "blocking": True, "detail": "an Omarchy update is already running; wait for it to finish"}
            real = preflight.check_update_lock

            def lock():
                # Free at preflight, taken by the time the update would start.
                frame = sys._getframe(1)
                while frame is not None and frame.f_code.co_name != "_install":
                    frame = frame.f_back
                return held if frame is not None else real()

            with mock.patch("osu.preflight.check_update_lock", side_effect=lock), mock.patch(
                "osu.health.run_checks"
            ) as checks:
                state, _out = _run_update(env, f'touch "{ran}"\nexit 0\n')
            self.assertFalse(ran.exists())
            checks.assert_not_called()
            self.assertIn("Nothing was installed", state["detail"])
            self.assertIn("already running", state["detail"])
            self.assertFalse(state["packages_changed"])
            self.assertEqual(state["phase"], "failed")

    def test_a_transcript_means_this_run_got_the_lock(self) -> None:
        found = updatelog.analyze("Omarchy takes a snapshot first.\n", "", ALREADY + "\n")
        self.assertFalse(found["already_running"])

    def test_the_transcript_never_says_already_running(self) -> None:
        self.assertFalse(updatelog.analyze(ALREADY + "\n", "", "")["already_running"])

    def test_package_or_hook_output_cannot_spoof_it(self) -> None:
        for line in (
            f"==> foo-git: {ALREADY}",
            f"{ALREADY} (from a post-install hook)",
            f"echo '{ALREADY}'",
        ):
            with self.subTest(line=line):
                self.assertFalse(updatelog.analyze("", "", line + "\n")["already_running"])

    def test_aur_output_in_the_transcript_keeps_the_run_health_checked(self) -> None:
        with TempHome() as env:
            body = UPGRADED + f'echo "==> aur: {ALREADY}" | tee "$LOG"\nexit 1\n'
            with mock.patch("osu.health.run_checks", return_value=[]) as checks:
                state, _out = _run_update(env, body)
            checks.assert_called()
            self.assertNotIn("Another Omarchy update was already running", state["detail"])
            self.assertTrue(state["packages_changed"])


class BootUnverifiedPriorityTests(unittest.TestCase):
    """Finding 2b: the "Do not reboot" warning is never dropped."""

    def test_boot_unverified_outranks_every_other_reason(self) -> None:
        outcome = {"boot_unverified": True, "conflict": True, "already_running": True, "free_space": True}
        reason = flow.failure_reason(1, outcome)
        self.assertTrue(reason.startswith("Omarchy could not verify the updated boot files."))
        self.assertIn(flow.BOOT_DO_NOT_REBOOT, reason)
        self.assertIn(flow.BOOT_DO_NOT_REBOOT, flow.failure_reason(130, {"boot_unverified": True}))

    BOOT = (
        UPGRADED
        + "echo \"The update is not finished: its boot files did not pass verification (see above). "
        'Do not reboot until omarchy update completes." > "$LOG"\nexit 1\n'
    )

    def test_the_warning_stays_when_the_reason_does_not_carry_it(self) -> None:
        with TempHome() as env:
            with mock.patch("osu.flow.failure_reason", return_value="omarchy update exited with status 1."):
                state, _out = _run_update(env, self.BOOT)
            self.assertIn("Omarchy could not verify the boot files. Do not reboot", state["detail"])

    def test_unverified_boot_files_without_a_package_change_still_say_do_not_reboot(self) -> None:
        body = (
            "echo \"The update is not finished: its boot files did not pass verification (see above). "
            'Do not reboot until omarchy update completes." > "$LOG"\nexit 1\n'
        )
        with TempHome() as env:
            with mock.patch("osu.health.run_checks", return_value=[]) as checks:
                state, _out = _run_update(env, body, "linux 1 -> 2")
            checks.assert_called()
            self.assertFalse(state["reboot_needed"])
            self.assertFalse(state["packages_changed"])
            self.assertNotIn("Nothing was installed", state["detail"])
            self.assertIn(flow.BOOT_DO_NOT_REBOOT, state["detail"])
            self.assertEqual(state["last_result"], "install_failed")

    def test_boot_unverified_outranks_already_running(self) -> None:
        with TempHome() as env:
            body = f'echo "{ALREADY}"\necho "omarchy-boot-rebuild: pacman install hook failed" >&2\nexit 1\n'
            with mock.patch("osu.health.run_checks", return_value=[]) as checks:
                state, _out = _run_update(env, body, "linux 1 -> 2")
            checks.assert_called()
            self.assertFalse(state["reboot_needed"])
            self.assertIn(flow.BOOT_DO_NOT_REBOOT, state["detail"])

    def test_the_warning_is_not_repeated_when_the_reason_carries_it(self) -> None:
        with TempHome() as env:
            state, _out = _run_update(env, self.BOOT)
            self.assertEqual(state["detail"].count("Do not reboot until omarchy update completes"), 1)


class UninstallTests(unittest.TestCase):
    """Findings 3 and 5: symlinks are never deleted; hyprland.lua is rewritten only atomically and only on change."""

    def _uninstall(self, home: Path) -> subprocess.CompletedProcess:
        env = os.environ.copy()
        env.update(
            {
                "HOME": str(home),
                "XDG_CONFIG_HOME": str(home / ".config"),
                "XDG_STATE_HOME": str(home / ".local" / "state"),
                "XDG_DATA_HOME": str(home / ".local" / "share"),
                "XDG_CACHE_HOME": str(home / ".cache"),
                "OSU_SKIP_SYSTEMCTL": "1",
                # No hyprctl, systemctl, or omarchy from the host.
                "PATH": "/usr/bin:/bin",
            }
        )
        done = subprocess.run(["bash", str(ROOT / "uninstall.sh")], env=env, capture_output=True, text=True)
        self.assertEqual(done.returncode, 0, done.stderr + done.stdout)
        return done

    def test_symlinked_owned_looking_files_are_left_alone(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp) / "home"
            elsewhere = Path(tmp) / "elsewhere"
            elsewhere.mkdir()
            data = home / ".local" / "share"
            links = {
                home / ".config" / "systemd" / "user" / "omarchy-safe-update.service": "# Managed by omarchy-safe-update\n",
                home / ".config" / "hypr" / "omarchy-safe-update.lua": "-- Managed by omarchy-safe-update\n",
                home / ".config" / "hypr" / "omarchy-safe-update.conf": "# Managed by omarchy-safe-update\n",
                data / "applications" / "omarchy-safe-update.desktop": "X-Omarchy-Safe-Update=true\n",
                data / "icons" / "hicolor" / "scalable" / "apps" / "omarchy-safe-update.svg": "<!-- Omarchy Safe Update -->\n",
            }
            for index, (link, text) in enumerate(links.items()):
                target = elsewhere / f"target-{index}"
                target.write_text(text, encoding="utf-8")
                link.parent.mkdir(parents=True, exist_ok=True)
                link.symlink_to(target)
            done = self._uninstall(home)
            for index, link in enumerate(links):
                with self.subTest(link=link.name):
                    self.assertTrue(link.is_symlink())
                    self.assertTrue((elsewhere / f"target-{index}").exists())
                    self.assertIn(str(link), done.stdout)

    def test_unchanged_hyprland_lua_is_not_rewritten(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp) / "home"
            hypr = home / ".config" / "hypr"
            hypr.mkdir(parents=True)
            main = hypr / "hyprland.lua"
            main.write_text("-- see omarchy-safe-update docs\nrequire('hypr.bindings')\n", encoding="utf-8")
            os.utime(main, ns=(1_000_000_000, 1_000_000_000))
            before = main.stat()
            self._uninstall(home)
            after = main.stat()
            self.assertEqual((after.st_ino, after.st_mtime_ns), (before.st_ino, before.st_mtime_ns))

    def test_hyprland_lua_is_replaced_atomically_with_its_mode(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp) / "home"
            hypr = home / ".config" / "hypr"
            hypr.mkdir(parents=True)
            main = hypr / "hyprland.lua"
            main.write_text('require("hypr.omarchy-safe-update")\nrequire("hypr.bindings")\n', encoding="utf-8")
            main.chmod(0o640)
            before = main.stat()
            self._uninstall(home)
            after = main.stat()
            self.assertEqual(main.read_text(encoding="utf-8"), 'require("hypr.bindings")\n')
            self.assertEqual(after.st_mode & 0o777, 0o640)
            # A rename, not an in-place truncate and rewrite.
            self.assertNotEqual(after.st_ino, before.st_ino)
            self.assertEqual(sorted(p.name for p in hypr.iterdir()), ["hyprland.lua"])

    def test_a_symlinked_hyprland_lua_keeps_its_link(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp) / "home"
            hypr = home / ".config" / "hypr"
            hypr.mkdir(parents=True)
            dotfiles = Path(tmp) / "dotfiles"
            dotfiles.mkdir()
            real = dotfiles / "hyprland.lua"
            real.write_text('require("hypr.omarchy-safe-update")\n-- rest\n', encoding="utf-8")
            (hypr / "hyprland.lua").symlink_to(real)
            self._uninstall(home)
            self.assertTrue((hypr / "hyprland.lua").is_symlink())
            self.assertEqual(real.read_text(encoding="utf-8"), "-- rest\n")


class TemplateTests(unittest.TestCase):
    """Finding 4a: a malformed translation can neither match everything nor backtrack without bound."""

    def test_templates_need_enough_fixed_text(self) -> None:
        for text in ("%1", "%1 %2", "  %1  ", "ab%1cd", "%1%2%3", ""):
            with self.subTest(text=text):
                self.assertIsNone(updatelog._template(text))

    def test_placeholder_count_is_capped(self) -> None:
        many = "".join(f"word{index} %{index} " for index in range(1, updatelog.MAX_TEMPLATE_PLACEHOLDERS + 2))
        self.assertIsNone(updatelog._template(many))
        few = "".join(f"word{index} %{index} " for index in range(1, updatelog.MAX_TEMPLATE_PLACEHOLDERS + 1))
        self.assertIsNotNone(updatelog._template(few))

    def test_empty_literals_leave_no_empty_parts(self) -> None:
        pattern = updatelog._template("%1 Retry with %2 %3 now please")
        self.assertIsNotNone(pattern)
        self.assertEqual(pattern.parts, ("Retry with", "now please"))
        self.assertTrue(pattern.open_start)
        self.assertFalse(pattern.open_end)

    def test_search_and_fullmatch_follow_the_template(self) -> None:
        mise = updatelog._template(updatelog.ENGLISH["update.miseFailed"])
        line = updatelog.ENGLISH["update.miseFailed"].replace("%1", "'omarchy update mise'")
        self.assertTrue(mise.search(line))
        self.assertTrue(mise.search("prefix " + line + " suffix"))
        self.assertTrue(mise.fullmatch(line))
        self.assertFalse(mise.fullmatch("prefix " + line))
        self.assertFalse(mise.fullmatch(line + " suffix"))
        self.assertFalse(mise.search(line.replace("to retry.", "")))
        exact = updatelog._template(ALREADY)
        self.assertTrue(exact.fullmatch(ALREADY))
        self.assertFalse(exact.fullmatch(ALREADY + ALREADY))
        self.assertFalse(exact.fullmatch(ALREADY[:-1]))
        # The two ends may not overlap.
        both = updatelog._template("abcdabcd %1 abcdabcd")
        self.assertFalse(both.fullmatch("abcdabcd"))
        self.assertTrue(both.fullmatch("abcdabcd abcdabcd"))
        # Order matters.
        ordered = updatelog._template("first part %1 second part")
        self.assertFalse(ordered.search("second part then first part"))

    def test_english_templates_still_compile(self) -> None:
        for key, text in updatelog.ENGLISH.items():
            with self.subTest(key=key):
                self.assertIsNotNone(updatelog._template(text))

    def _catalog_home(self, env: TempHome, catalog) -> None:
        omarchy = env.root / "omarchy-path"
        folder = omarchy / "default" / "i18n" / "xx"
        folder.mkdir(parents=True)
        (folder / "cli.json").write_text(json.dumps(catalog), encoding="utf-8")
        language = Path(os.environ.get("XDG_CONFIG_HOME") or env.home / ".config") / "omarchy" / "language"
        language.parent.mkdir(parents=True, exist_ok=True)
        language.write_text("xx\n", encoding="utf-8")
        os.environ["OMARCHY_PATH"] = str(omarchy)

    def test_a_malformed_catalog_matches_nothing_ordinary(self) -> None:
        with TempHome() as env:
            old = os.environ.get("OMARCHY_PATH")
            try:
                self._catalog_home(env, {key: "%1" for key in updatelog.ENGLISH})
                self.assertEqual(updatelog._language(), "xx")
                found = updatelog.analyze("ordinary output line\n", "", "")
                for name in updatelog.KEYS:
                    with self.subTest(name=name):
                        self.assertFalse(found[name])
            finally:
                if old is None:
                    os.environ.pop("OMARCHY_PATH", None)
                else:
                    os.environ["OMARCHY_PATH"] = old

    def test_a_pathological_catalog_and_line_stay_linear(self) -> None:
        # A backtracking regex for this template takes hours on one such line.
        with TempHome() as env:
            old = os.environ.get("OMARCHY_PATH")
            try:
                self._catalog_home(
                    env, {key: "aa %1 aa %2 aa %3 zz" for key in updatelog.ENGLISH}
                )
                patterns = updatelog.markers()["mise_failed"]
                self.assertTrue(any(p.parts == ("aa", "aa", "aa", "zz") for p in patterns))
                text = ("aa" * 4000 + "\n") * 200
                start = time.monotonic()
                found = updatelog.analyze(text, "", "")
                self.assertLess(time.monotonic() - start, 5)
                self.assertFalse(found["mise_failed"])
                self.assertTrue(updatelog.analyze("aa x aa y aa z zz\n", "", "")["mise_failed"])
            finally:
                if old is None:
                    os.environ.pop("OMARCHY_PATH", None)
                else:
                    os.environ["OMARCHY_PATH"] = old


class SafeReadTests(unittest.TestCase):
    """Findings 4b and 6b: language, catalog and mark() never follow a symlink or block on a FIFO."""

    def test_language_through_a_symlink_is_ignored(self) -> None:
        with TempHome() as env:
            real = env.root / "lang"
            real.write_text("de\n", encoding="utf-8")
            language = Path(os.environ.get("XDG_CONFIG_HOME") or env.home / ".config") / "omarchy" / "language"
            language.parent.mkdir(parents=True, exist_ok=True)
            language.symlink_to(real)
            self.assertEqual(updatelog._language(), "en")

    def test_language_fifo_does_not_block(self) -> None:
        with TempHome() as env:
            language = Path(os.environ.get("XDG_CONFIG_HOME") or env.home / ".config") / "omarchy" / "language"
            language.parent.mkdir(parents=True, exist_ok=True)
            os.mkfifo(language)
            self.assertEqual(updatelog._language(), "en")

    def test_catalog_symlink_and_fifo_are_skipped(self) -> None:
        with TempHome() as env:
            old = os.environ.get("OMARCHY_PATH")
            try:
                omarchy = env.root / "omarchy-path"
                folder = omarchy / "default" / "i18n" / "xx"
                folder.mkdir(parents=True)
                real = env.root / "real.json"
                real.write_text(json.dumps({"update.alreadyRunning": "spoofed sentence here"}), encoding="utf-8")
                (folder / "cli.json").symlink_to(real)
                os.environ["OMARCHY_PATH"] = str(omarchy)
                with mock.patch("osu.updatelog._omarchy_paths", return_value=[omarchy]):
                    self.assertEqual(updatelog._catalog("xx"), {})
                    (folder / "cli.json").unlink()
                    os.mkfifo(folder / "cli.json")
                    self.assertEqual(updatelog._catalog("xx"), {})
                    (folder / "cli.json").unlink()
                    real.replace(folder / "cli.json")
                    self.assertEqual(updatelog._catalog("xx"), {"update.alreadyRunning": "spoofed sentence here"})
            finally:
                if old is None:
                    os.environ.pop("OMARCHY_PATH", None)
                else:
                    os.environ["OMARCHY_PATH"] = old

    def test_mark_reads_one_descriptor(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            log = Path(tmp) / "log"
            log.write_bytes(b"x" * (updatelog.MAX_HEAD_BYTES + 10))
            with mock.patch.object(Path, "lstat", side_effect=AssertionError("lstat used")):
                found = updatelog.mark(log)
            self.assertTrue(found["exists"])
            self.assertEqual(found["size"], updatelog.MAX_HEAD_BYTES + 10)
            self.assertEqual(found["head"], b"x" * updatelog.MAX_HEAD_BYTES)

    def test_mark_refuses_symlinks_and_fifos(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            real = Path(tmp) / "real"
            real.write_text("hello", encoding="utf-8")
            link = Path(tmp) / "link"
            link.symlink_to(real)
            fifo = Path(tmp) / "fifo"
            os.mkfifo(fifo)
            self.assertEqual(updatelog.mark(link), {"exists": False})
            self.assertEqual(updatelog.mark(fifo), {"exists": False})
            self.assertEqual(updatelog.mark(Path(tmp) / "missing"), {"exists": False})


class SnapshotNumberTests(unittest.TestCase):
    """Finding 6a: Unicode digits never reach int()."""

    def test_superscripts_are_ignored_everywhere(self) -> None:
        self.assertIsNone(snapshot._number("²"))
        self.assertIsNone(snapshot._number("٣"))
        self.assertIsNone(snapshot._number("0"))
        self.assertEqual(snapshot._number("12"), 12)
        with tempfile.TemporaryDirectory() as tmp:
            for name in ("²", "3", "¹²", "x"):
                (Path(tmp) / name).mkdir()
            self.assertEqual(snapshot._numbers_in_dir(Path(tmp)), [3])
            store = Path(tmp) / "store"
            store.mkdir()
            (store / "entries").write_text("snapshot-²\tx\nsnapshot-4\ty\n", encoding="utf-8")
            with mock.patch("osu.snapshot.BOOT_STORE", store):
                self.assertEqual(snapshot._numbers_from_boot_entries(), [4])

    def test_snapper_output_with_superscripts(self) -> None:
        with mock.patch("osu.snapshot.which", return_value=True):
            runner = lambda argv, timeout=15: Result(list(argv), 0, "number\n²\n5\n", "")  # noqa: E731
            self.assertEqual(snapshot._numbers_from_snapper(runner), {5: ""})


class LockStateTests(unittest.TestCase):
    """Finding 6c: the lock is opened relative to the folder descriptor that was checked."""

    def _private(self, tmp: str) -> Path:
        folder = Path(tmp) / "run"
        folder.mkdir(mode=0o700)
        folder.chmod(0o700)
        return folder

    def test_lock_is_opened_with_dir_fd(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            lock = self._private(tmp) / "omarchy-update.lock"
            lock.write_text("", encoding="utf-8")
            real_open = os.open
            calls = []

            def spy(path, flags, *args, **kwargs):
                calls.append((str(path), flags, kwargs.get("dir_fd")))
                return real_open(path, flags, *args, **kwargs)

            with mock.patch("osu.preflight.os.open", side_effect=spy):
                self.assertEqual(preflight._lock_state(lock), "free")
            dir_call, lock_call = calls
            self.assertTrue(dir_call[1] & os.O_DIRECTORY and dir_call[1] & os.O_NOFOLLOW)
            self.assertEqual(lock_call[0], "omarchy-update.lock")
            self.assertIsNotNone(lock_call[2])

    def test_held_lock_is_still_seen(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            lock = self._private(tmp) / "omarchy-update.lock"
            lock.write_text("", encoding="utf-8")
            with open(lock, "rb") as handle:
                fcntl.flock(handle.fileno(), fcntl.LOCK_EX)
                self.assertEqual(preflight._lock_state(lock), "held")

    def test_a_symlinked_folder_is_not_followed(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            real = self._private(tmp)
            (real / "omarchy-update.lock").write_text("", encoding="utf-8")
            link = Path(tmp) / "link"
            link.symlink_to(real)
            with open(real / "omarchy-update.lock", "rb") as handle:
                fcntl.flock(handle.fileno(), fcntl.LOCK_EX)
                self.assertEqual(preflight._lock_state(link / "omarchy-update.lock"), "free")

    def test_a_folder_swapped_after_the_check_fails_closed(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            first = self._private(tmp)
            other = Path(tmp) / "other"
            other.mkdir(mode=0o700)
            other.chmod(0o700)
            real_lstat = Path.lstat

            def lstat(self_path):
                # The check sees one folder; the open lands on another.
                return real_lstat(other) if self_path == first else real_lstat(self_path)

            with mock.patch.object(Path, "lstat", lstat):
                self.assertEqual(preflight._lock_state(first / "omarchy-update.lock"), "unknown")


class EarlyStopSnapshotTests(unittest.TestCase):
    """Finding 6d: no snapshot claim or stale warning for a run that changed nothing."""

    def test_already_running_never_claims_the_other_updates_snapshot(self) -> None:
        with TempHome() as env:
            body = f'echo "{ALREADY}"\nexit 1\n'
            with mock.patch("osu.snapshot.snapshot_plan", return_value=dict(CONFIGURED)), mock.patch(
                "osu.snapshot.root_snapshots", side_effect=[{"snapper": [5]}, {"snapper": [5, 6]}]
            ) as newest, mock.patch("osu.health.run_checks") as checks:
                state, _out = _run_update(env, body)
            checks.assert_not_called()
            self.assertEqual(newest.call_count, 1)
            self.assertFalse(state["snapshot_taken"])
            self.assertIsNone(state["snapshot_number"])
            self.assertEqual(state["update_warnings"], [])
            self.assertIn("Another Omarchy update was already running", state["detail"])

    def test_interrupted_before_packages_changed_records_no_snapshot_warning(self) -> None:
        with TempHome() as env:
            with mock.patch("osu.snapshot.snapshot_plan", return_value=dict(CONFIGURED)), mock.patch(
                "osu.snapshot.root_snapshots", return_value={"snapper": [5]}
            ):
                state, _out = _run_update(env, "exit 130\n")
            self.assertFalse(state["packages_changed"])
            self.assertEqual(state["update_warnings"], [])
            self.assertIn("Nothing was installed", state["detail"])

    def test_a_missing_snapshot_still_warns_once_packages_changed(self) -> None:
        with TempHome() as env:
            with mock.patch("osu.snapshot.snapshot_plan", return_value=dict(CONFIGURED)), mock.patch(
                "osu.snapshot.root_snapshots", return_value={"snapper": [5]}
            ), mock.patch("osu.health.run_checks", return_value=[]):
                state, _out = _run_update(env, UPGRADED + "exit 130\n")
            self.assertTrue(state["packages_changed"])
            self.assertTrue(any("snapshot" in line for line in state["update_warnings"]))


if __name__ == "__main__":
    unittest.main()
