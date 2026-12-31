"""Regressions for the five open PR #3 findings (Bugbot and Gemini, round 2)."""

from __future__ import annotations

import sys
import time
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "lib"))
sys.path.insert(0, str(ROOT / "tests"))

from helpers import TempHome
from osu import snapshot, updatelog
from osu.runner import Result
from test_security_round_46f0566 import CONFIGURED, UPGRADED, _run_update

STEP = updatelog.ENGLISH["update.systemPackages"]


class PreUpdateSnapshotTests(unittest.TestCase):
    """Bugbot High: rollback never names a snapshot taken after packages changed."""

    verify = staticmethod(snapshot.verify_taken)

    def test_one_new_snapshot_is_named(self) -> None:
        verdict = self.verify({"snapshots-dir": [3, 4]}, {"snapshots-dir": [3, 4, 5]}, {"transcript_read": True, "snapshot_started": True})
        self.assertEqual((verdict["status"], verdict["number"]), ("taken", 5))

    def test_several_new_snapshots_without_kinds_name_none(self) -> None:
        # Omarchy's 5, then a snap-pac pre/post pair 6 and 7 around the package step.
        verdict = self.verify({"snapshots-dir": [4]}, {"snapshots-dir": [4, 5, 6, 7]}, {"transcript_read": True, "snapshot_started": True})
        self.assertTrue(verdict["taken"])
        self.assertIsNone(verdict["number"])
        self.assertIn("omarchy snapshot list", verdict["detail"])
        self.assertNotIn("snapshot 7", verdict["detail"])

    def test_snapper_kinds_pick_the_earliest_omarchy_snapshot(self) -> None:
        after = {"snapper": {4: "omarchy", 5: "omarchy", 6: "pacman", 7: "pacman", 8: "other"}}
        verdict = self.verify({"snapper": {4: "omarchy"}}, after, {"snapshot_started": True})
        self.assertEqual((verdict["status"], verdict["number"], verdict["source"]), ("taken", 5, "snapper"))

    def test_a_timeline_snapshot_before_omarchys_does_not_hide_it(self) -> None:
        after = {"snapper": {4: "other", 5: "other", 6: "omarchy", 7: "pacman"}}
        self.assertEqual(self.verify({"snapper": {4: "other"}}, after, {"snapshot_started": True})["number"], 6)

    def test_a_pacman_snapshot_before_omarchys_names_none(self) -> None:
        after = {"snapper": {4: "other", 5: "pacman", 6: "omarchy"}}
        verdict = self.verify({"snapper": {4: "other"}}, after, {"snapshot_started": True})
        self.assertEqual(verdict["status"], "taken")
        self.assertIsNone(verdict["number"])

    def test_snapper_kind_does_not_name_snapshot_before_snapshot_step(self) -> None:
        # omarchy update stopped before omarchy-snapshot; another single/number snapshot appeared.
        after = {"snapper": {4: "omarchy", 5: "omarchy"}}
        verdict = self.verify({"snapper": {4: "omarchy"}}, after, {"transcript_read": True})
        self.assertEqual(verdict["status"], "unknown")
        self.assertFalse(verdict["taken"])
        self.assertIsNone(verdict["number"])

    def test_snapper_kind_gap_before_omarchy_snapshot_names_none(self) -> None:
        # Snapshot 5 was deleted during the run; surviving 6 may post-date package changes.
        after = {"snapper": {4: "omarchy", 6: "omarchy"}}
        verdict = self.verify({"snapper": {4: "omarchy"}}, after, {"snapshot_started": True})
        self.assertEqual(verdict["status"], "taken")
        self.assertIsNone(verdict["number"])
        self.assertIn("omarchy snapshot list", verdict["detail"])

    def test_empty_transcript_with_truncated_terminal_does_not_name_snapshot(self) -> None:
        # read_since returns "" when the transcript file was unchanged; that does not
        # cover an evicted terminal prefix for either unknown-kind or snapper sources.
        found = updatelog.analyze("", "", STEP + "\n", terminal_truncated=True)
        self.assertTrue(found["transcript_read"])
        self.assertFalse(found["transcript_has_output"])
        for before, after in (
            ({"snapshots-dir": [4]}, {"snapshots-dir": [4, 5]}),
            ({"snapper": {4: "omarchy"}}, {"snapper": {4: "omarchy", 5: "omarchy"}}),
        ):
            verdict = self.verify(before, after, found)
            self.assertEqual(verdict["status"], "unknown")
            self.assertIsNone(verdict["number"])

    def test_only_other_snapshots_are_not_omarchys(self) -> None:
        after = {"snapper": {4: "other", 5: "pacman", 6: "pacman", 7: "other"}}
        verdict = self.verify({"snapper": {4: "other"}}, after)
        self.assertEqual(verdict["status"], "not_taken")
        self.assertIsNone(verdict["number"])

    def test_omarchy_skipping_its_snapshot_disowns_any_new_one(self) -> None:
        verdict = self.verify({"snapshots-dir": [4]}, {"snapshots-dir": [4, 5]}, {"snapshot_failed": True})
        self.assertEqual(verdict["status"], "not_taken")
        self.assertIsNone(verdict["number"])

    def test_a_lone_snapshot_is_not_named_when_the_output_was_not_seen_whole(self) -> None:
        seen = {"transcript_read": False, "terminal_truncated": True, "snapshot_started": True}
        verdict = self.verify({"snapshots-dir": [4]}, {"snapshots-dir": [4, 5]}, seen)
        self.assertEqual(verdict["status"], "unknown")
        self.assertIsNone(verdict["number"])

    def test_a_lone_snapshot_past_a_gap_is_not_named(self) -> None:
        # Omarchy's 5 was deleted during the run; the survivor 6 may be later.
        verdict = self.verify({"boot-entries": [4]}, {"boot-entries": [4, 6]}, {"transcript_read": True, "snapshot_ok": True})
        self.assertTrue(verdict["taken"])
        self.assertIsNone(verdict["number"])

    def test_snapper_kinds_win_over_a_plain_listing(self) -> None:
        before = {"snapshots-dir": [4], "snapper": {4: "omarchy"}}
        after = {"snapshots-dir": [4, 5], "snapper": {4: "omarchy", 5: "pacman"}}
        verdict = self.verify(before, after, {"transcript_read": True, "snapshot_started": True})
        self.assertEqual(verdict["source"], "snapper")
        self.assertIsNone(verdict["number"])
        self.assertEqual(verdict["status"], "not_taken")

    def test_no_sign_of_omarchys_snapshot_step_names_none(self) -> None:
        # omarchy update stopped before omarchy-snapshot; a timeline snapshot appeared.
        verdict = self.verify({"boot-entries": [4]}, {"boot-entries": [4, 5]}, {"transcript_read": True})
        self.assertEqual(verdict["status"], "unknown")
        self.assertIsNone(verdict["number"])

    def test_a_boot_entry_is_not_named_when_omarchys_own_entry_failed(self) -> None:
        found = {"transcript_read": True, "snapshot_boot_entry_failed": True, "snapshot_failed": True}
        verdict = self.verify({"boot-entries": [4]}, {"boot-entries": [4, 5]}, found)
        self.assertTrue(verdict["taken"])
        self.assertIsNone(verdict["number"])
        self.assertIn("omarchy snapshot list", verdict["detail"])

    def test_snapper_rows_carry_their_kind(self) -> None:
        out = "number,type,cleanup\n0,single,\n4,single,number\n5,pre,number\n6,post,number\n7,single,timeline\n"
        with mock.patch("osu.snapshot.which", return_value=True):
            found = snapshot._numbers_from_snapper(lambda argv, timeout=15: Result(list(argv), 0, out, ""))
        self.assertEqual(found, {4: "omarchy", 5: "pacman", 6: "pacman", 7: "other"})

    def test_the_install_never_records_the_newest_of_several(self) -> None:
        with TempHome() as env:
            seen = [{"snapshots-dir": [4]}, {"snapshots-dir": [4, 5, 6, 7]}]
            with mock.patch("osu.snapshot.snapshot_plan", return_value=dict(CONFIGURED)), mock.patch(
                "osu.snapshot.root_snapshots", side_effect=seen
            ), mock.patch("osu.health.run_checks", return_value=[]):
                state, out = _run_update(env, UPGRADED + "exit 1\n")
            self.assertTrue(state["snapshot_taken"])
            self.assertIsNone(state["snapshot_number"])
            self.assertNotIn("snapshot boot 7", out)
            self.assertIn("omarchy snapshot list", out)


class PacmanAttributionTests(unittest.TestCase):
    """Bugbot Medium: another pacman's changes are never this run's."""

    CHANGE = "[2026-12-31T10:00:02-0500] [ALPM] upgraded foo (1 -> 2)\n"

    def test_changes_without_this_runs_package_step_are_unattributed(self) -> None:
        found = updatelog.analyze("", self.CHANGE, "Synchronizing\n")
        self.assertIsNone(found["packages_changed"])
        self.assertTrue(found["changes_unattributed"])

    def test_changes_after_this_runs_package_step_count(self) -> None:
        found = updatelog.analyze("", self.CHANGE, STEP + "\n")
        self.assertTrue(found["packages_changed"])
        self.assertFalse(found["changes_unattributed"])

    def test_the_heading_must_be_a_line_of_its_own(self) -> None:
        found = updatelog.analyze("", self.CHANGE, "==> aur: please " + STEP + " soon\n")
        self.assertIsNone(found["packages_changed"])
        colored = updatelog.analyze("", self.CHANGE, "\x1b[32m\n" + STEP + "\x1b[0m\n")
        self.assertTrue(colored["packages_changed"])

    def test_the_keyring_step_counts_as_this_runs(self) -> None:
        found = updatelog.analyze("", self.CHANGE, updatelog.ENGLISH["update.signingKeys"] + "\n")
        self.assertTrue(found["packages_changed"])

    def test_a_short_translated_heading_still_counts(self) -> None:
        catalog = {"update.systemPackages": "更新系统软件包"}
        with mock.patch("osu.updatelog._language", return_value="zh-CN"), mock.patch(
            "osu.updatelog._catalog", side_effect=lambda language: catalog if language == "zh-CN" else {}
        ):
            self.assertTrue(updatelog.analyze("", self.CHANGE, "更新系统软件包\n")["packages_changed"])
            self.assertIsNone(updatelog.analyze("", self.CHANGE, "其他 更新系统软件包\n")["packages_changed"])

    def test_a_refused_pacman_lock_disowns_the_changes(self) -> None:
        refused = STEP + "\nerror: failed to init transaction (unable to lock database)\n"
        found = updatelog.analyze("", self.CHANGE, refused)
        self.assertIsNone(found["packages_changed"])
        self.assertTrue(found["changes_unattributed"])

    def test_translated_pacman_lock_refusal_disowns_the_changes(self) -> None:
        keyring = updatelog.ENGLISH["update.signingKeys"]
        # Even without locale catalogs, pacman's lock-path hint is untranslated.
        by_path = keyring + "\n  可以删除 /var/lib/pacman/db.lck\n"
        found = updatelog.analyze("", self.CHANGE, by_path)
        self.assertIsNone(found["packages_changed"])
        self.assertTrue(found["changes_unattributed"])

        # Localized pacman/libalpm gettext messages also disown changes (including mixed fallback).
        class FakeCatalog:
            def __init__(self, mapping: dict[str, str]) -> None:
                self.mapping = mapping

            def gettext(self, msg: str) -> str:
                return self.mapping.get(msg, msg)

        def fake_translation(domain: str, languages=None):
            if domain == "pacman":
                return FakeCatalog({"failed to init transaction (%s)\n": "无法初始化事务处理 (%s)\n"})
            if domain == "libalpm":
                return FakeCatalog({"unable to lock database": "无法锁定数据库"})
            raise OSError(domain)

        with mock.patch.dict("os.environ", {"LC_ALL": "zh_CN.UTF-8"}), mock.patch(
            "osu.updatelog.gettext.translation", side_effect=fake_translation
        ):
            for err in (
                "error: 无法初始化事务处理 (无法锁定数据库)",
                "error: failed to init transaction (无法锁定数据库)",
            ):
                with self.subTest(err=err):
                    res = updatelog.analyze("", self.CHANGE, f"{keyring}\n{err}\n")
                    self.assertIsNone(res["packages_changed"])
                    self.assertTrue(res["changes_unattributed"])

    def test_gettext_language_priority_list_is_read(self) -> None:
        """LANGUAGE (GNU gettext's priority list) may name locales without an uppercase territory."""
        cases = (
            ({"LANG": "en_US.UTF-8", "LANGUAGE": "zh_cn:zh"}, ["zh_cn", "zh", "en_US.UTF-8"]),
            ({"LC_MESSAGES": "de_de.UTF-8", "LANGUAGE": ":pt_BR::es_419:"}, ["pt_BR", "es_419", "de_de.UTF-8"]),
            # gettext ignores LANGUAGE when the message locale is C or unset.
            ({"LC_ALL": "C.UTF-8", "LANG": "zh_CN.UTF-8", "LANGUAGE": "zh_CN:zh"}, ["zh_CN.UTF-8"]),
            ({"LANGUAGE": "zh_CN:zh"}, []),
            # Unsafe names never reach gettext.
            ({"LANG": "en_US.UTF-8", "LANGUAGE": "../../tmp/x:zh"}, ["zh", "en_US.UTF-8"]),
        )
        for env, expected in cases:
            with self.subTest(env=env), mock.patch.dict("os.environ", env, clear=True), mock.patch(
                "osu.updatelog._language", return_value="en"
            ):
                self.assertEqual(updatelog._gettext_locales(), expected)

    def test_language_list_locale_disowns_translated_lock_refusal(self) -> None:
        keyring = updatelog.ENGLISH["update.signingKeys"]

        class FakeCatalog:
            def __init__(self, mapping: dict[str, str]) -> None:
                self.mapping = mapping

            def gettext(self, msg: str) -> str:
                return self.mapping.get(msg, msg)

        def fake_translation(domain: str, languages=None):
            if languages != ["zh"]:
                raise OSError(languages)
            if domain == "pacman":
                return FakeCatalog({"failed to init transaction (%s)\n": "无法初始化事务处理 (%s)\n"})
            return FakeCatalog({"unable to lock database": "无法锁定数据库"})

        env = {"LANG": "en_US.UTF-8", "LANGUAGE": "zh"}
        with mock.patch.dict("os.environ", env, clear=True), mock.patch(
            "osu.updatelog._language", return_value="en"
        ), mock.patch("osu.updatelog.gettext.translation", side_effect=fake_translation):
            res = updatelog.analyze("", self.CHANGE, f"{keyring}\nerror: 无法初始化事务处理 (无法锁定数据库)\n")
            self.assertIsNone(res["packages_changed"])
            self.assertTrue(res["changes_unattributed"])
            # The untranslated lock path still disowns changes without any catalog.
            res = updatelog.analyze("", self.CHANGE, f"{keyring}\n  可以删除 /var/lib/pacman/db.lck\n")
            self.assertIsNone(res["packages_changed"])
            self.assertTrue(res["changes_unattributed"])

    def test_unattributed_changes_do_not_drive_reboot_needed(self) -> None:
        with TempHome() as env:
            # Another pacman upgraded linux-firmware; this run never reached its package step.
            body = 'echo "[2026] [ALPM] upgraded linux-firmware (1 -> 2)" >> "$PACMAN"\nexit 1\n'
            with mock.patch("osu.health.run_checks", return_value=[]):
                state, _out = _run_update(env, body)
            self.assertIsNone(state["packages_changed"])
            self.assertFalse(state["reboot_needed"])

    def test_no_changes_still_means_nothing_changed(self) -> None:
        self.assertFalse(updatelog.analyze("", "", "")["packages_changed"])

    def test_a_failed_noop_update_never_claims_packages_changed(self) -> None:
        with TempHome() as env:
            # Another pacman wrote to pacman.log; this run never reached its package step.
            body = 'echo "[2026] [ALPM] upgraded foo (1 -> 2)" >> "$PACMAN"\nexit 1\n'
            with mock.patch("osu.health.run_checks", return_value=[]):
                state, _out = _run_update(env, body)
            self.assertIsNone(state["packages_changed"])
            self.assertNotIn("package change(s) were already applied", state["detail"])
            self.assertNotIn("Nothing was installed", state["detail"])
            self.assertIn("does not account for", state["detail"])

    def test_a_pacman_lock_taken_before_launch_stops_the_update(self) -> None:
        with TempHome() as env:
            ran = env.root / "ran"

            calls = []

            def lock_appears(_state):
                # Approval refreshes the news first; the install refreshes it
                # again after the backup, just before the last lock checks.
                calls.append(1)
                if len(calls) == 2:
                    (env.root / "db.lck").write_text("", encoding="utf-8")
                return []

            with mock.patch("osu.flow._late_news_refresh", side_effect=lock_appears):
                state, _out = _run_update(env, f"touch {ran}\nexit 0\n")
            self.assertFalse(ran.exists())
            self.assertEqual(state["label"], "Stopped")
            self.assertIn("pacman lock", state["detail"])
            self.assertIn("Nothing was installed", state["detail"])


    def test_the_lock_checks_come_after_the_baselines(self) -> None:
        with TempHome() as env:
            ran = env.root / "ran"

            def lock_during_baseline(_runner):
                (env.root / "db.lck").write_text("", encoding="utf-8")
                return {}

            with mock.patch("osu.snapshot.root_snapshots", side_effect=lock_during_baseline):
                state, _out = _run_update(env, f"touch {ran}\nexit 0\n")
            self.assertFalse(ran.exists())
            self.assertEqual(state["label"], "Stopped")


class FullChangeListTests(unittest.TestCase):
    """Bugbot Low: a restart-worthy change past the first 200 is never dropped."""

    def test_names_cover_every_change(self) -> None:
        text = "".join(f"[t] [ALPM] upgraded pkg{n} (1 -> 2)\n" for n in range(250)) + "[t] [ALPM] upgraded linux (1 -> 2)\n"
        found = updatelog.analyze(STEP + "\n", text)
        self.assertEqual(len(found["package_changes"]), 200)
        self.assertEqual(found["change_count"], 251)
        self.assertIn("linux", found["changed_names"])

    def test_a_failed_update_asks_for_a_restart_for_a_late_kernel(self) -> None:
        with TempHome() as env:
            body = (
                f'echo "{STEP}"\n'
                'i=0; while [ $i -lt 250 ]; do echo "[t] [ALPM] upgraded pkg$i (1 -> 2)" >> "$PACMAN"; i=$((i+1)); done\n'
                'echo "[t] [ALPM] upgraded linux (1 -> 2)" >> "$PACMAN"\nexit 1\n'
            )
            with mock.patch("osu.health.run_checks", return_value=[]):
                state, _out = _run_update(env, body)
            self.assertTrue(state["packages_changed"])
            self.assertTrue(state["reboot_needed"])


class AnsiBacktrackTests(unittest.TestCase):
    """Gemini Medium: a long run of $ after ESC [ is stripped in linear time."""

    def test_dollar_run_finishes_quickly(self) -> None:
        text = "\x1b[" + "$" * 50_000 + "\n"
        started = time.monotonic()
        updatelog.clean_lines(text)
        self.assertLess(time.monotonic() - started, 1.0)

    def test_dollar_is_still_an_intermediate_byte(self) -> None:
        self.assertEqual(updatelog.clean_lines("a\x1b[2$pb\n"), ["ab"])


class TerminalTailTests(unittest.TestCase):
    """Gemini Low: a truncated terminal tail never proves a lock refusal."""

    REFUSAL = updatelog.ENGLISH["update.alreadyRunning"] + "\n"

    def test_eviction_marks_the_tail_truncated(self) -> None:
        tail = updatelog.TerminalTail(limit=10)
        tail.feed("12345\n")
        self.assertFalse(tail.truncated)
        tail.feed("67890\n")
        self.assertTrue(tail.truncated)

    def test_truncated_tail_is_never_already_running(self) -> None:
        tail = updatelog.TerminalTail(limit=len(self.REFUSAL))
        tail.feed("pacman output that the tail lost\n")
        tail.feed(self.REFUSAL)
        self.assertEqual(tail.text(), self.REFUSAL)
        self.assertTrue(tail.truncated)
        found = updatelog.analyze("", "", tail.text(), terminal_truncated=tail.truncated)
        self.assertFalse(found["already_running"])
        self.assertTrue(updatelog.analyze("", "", tail.text())["already_running"])


if __name__ == "__main__":
    unittest.main()
