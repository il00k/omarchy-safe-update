from __future__ import annotations

import os
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "lib"))
sys.path.insert(0, str(ROOT / "tests"))

from helpers import TempHome
from osu import omakeel
from osu.config import load
from osu.flow import approve, check_now


class OmakeelDormantTests(unittest.TestCase):
    def test_hook_is_marked_inactive(self) -> None:
        self.assertFalse(omakeel.HOOK_ACTIVE)
        result = omakeel.pre_update_check({"omakeel": {"enabled": True, "block_on_urgent": True}})
        self.assertFalse(result["active"])
        self.assertFalse(result["ran"])
        self.assertFalse(result["blocked"])
        self.assertIn("not active", result["detail"])

    def test_config_drops_omakeel_keys(self) -> None:
        with TempHome() as env:
            path = env.home / ".config" / "omarchy-safe-update" / "config.toml"
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text("[omakeel]\nenabled = true\nblock_on_urgent = true\n", encoding="utf-8")
            cfg = load()
            self.assertNotIn("omakeel", cfg)

    def test_update_flow_does_not_import_or_call_the_hook(self) -> None:
        source = (ROOT / "lib" / "osu" / "flow.py").read_text(encoding="utf-8")
        self.assertNotIn("omakeel", source)
        self.assertNotIn("OmaKeel", source)

    def test_approve_does_not_run_a_present_scanner(self) -> None:
        with TempHome() as env:
            scanner = env.root / "omakeel-scan"
            marker = env.root / "scanned"
            scanner.write_text(f"#!/bin/sh\ntouch {marker}\n", encoding="utf-8")
            scanner.chmod(0o755)
            os.environ["OSU_OMAKEEL"] = str(scanner)
            mock = env.root / "omarchy-update"
            log = env.root / "update.log"
            mock.write_text(f"#!/bin/sh\necho ran > {log}\n", encoding="utf-8")
            mock.chmod(0o755)
            os.environ["OSU_OMARCHY_UPDATE"] = str(mock)
            os.environ["OSU_CHECKUPDATES"] = str(env.root / "checkupdates")
            Path(os.environ["OSU_CHECKUPDATES"]).write_text("#!/bin/sh\necho 'foo 1 -> 2'\n", encoding="utf-8")
            Path(os.environ["OSU_CHECKUPDATES"]).chmod(0o755)
            cfg = load()
            cfg["backup"]["require_snapshot"] = False
            cfg["health"]["network"] = False
            cfg["health"]["display"] = False
            cfg["health"]["shell"] = False
            cfg["health"]["retry_seconds"] = 0
            cfg["wait"]["enabled"] = False
            check_now(cfg, dry_run=True)
            state = approve(cfg, assume_yes=True, dry_run=False)
            self.assertTrue(log.exists())
            self.assertEqual(state["last_result"], "ok")
            self.assertFalse(marker.exists())

    def test_find_scanner_sees_an_override_without_running_it(self) -> None:
        with TempHome() as env:
            scanner = env.root / "omakeel-scan"
            scanner.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
            scanner.chmod(0o755)
            os.environ["OSU_OMAKEEL"] = str(scanner)
            self.assertEqual(omakeel.find_scanner(), scanner)


if __name__ == "__main__":
    unittest.main()
