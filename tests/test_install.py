from __future__ import annotations

import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


class InstallTests(unittest.TestCase):
    def test_install_and_uninstall_in_temp_home(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp) / "home"
            home.mkdir()
            env = os.environ.copy()
            env.update(
                {
                    "HOME": str(home),
                    "XDG_CONFIG_HOME": str(home / ".config"),
                    "XDG_STATE_HOME": str(home / ".local" / "state"),
                    "XDG_CACHE_HOME": str(home / ".cache"),
                    "XDG_DATA_HOME": str(home / ".local" / "share"),
                    "OSU_SKIP_SYSTEMCTL": "1",
                    "PATH": f"{home / '.local' / 'bin'}:{env.get('PATH', '')}",
                }
            )
            install = subprocess.run(["bash", str(ROOT / "install.sh")], env=env, capture_output=True, text=True)
            self.assertEqual(install.returncode, 0, install.stderr + install.stdout)
            binary = home / ".local" / "bin" / "omarchy-safe-update"
            self.assertTrue(binary.is_symlink())
            status = subprocess.run([str(binary), "status"], env=env, capture_output=True, text=True)
            self.assertEqual(status.returncode, 0, status.stderr)
            self.assertIn("Not checked yet", status.stdout)
            version = subprocess.run([str(binary), "--version"], env=env, capture_output=True, text=True)
            self.assertIn("0.1.0", version.stdout)
            uninstall = subprocess.run(["bash", str(ROOT / "uninstall.sh")], env=env, capture_output=True, text=True)
            self.assertEqual(uninstall.returncode, 0, uninstall.stderr + uninstall.stdout)
            self.assertFalse(binary.exists())

    def test_install_refuses_foreign_binary(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp) / "home"
            bindir = home / ".local" / "bin"
            bindir.mkdir(parents=True)
            foreign = bindir / "omarchy-safe-update"
            foreign.write_text("#!/bin/sh\necho foreign\n", encoding="utf-8")
            env = os.environ.copy()
            env.update(
                {
                    "HOME": str(home),
                    "XDG_CONFIG_HOME": str(home / ".config"),
                    "XDG_STATE_HOME": str(home / ".local" / "state"),
                    "XDG_DATA_HOME": str(home / ".local" / "share"),
                    "OSU_SKIP_SYSTEMCTL": "1",
                }
            )
            install = subprocess.run(["bash", str(ROOT / "install.sh")], env=env, capture_output=True, text=True)
            self.assertNotEqual(install.returncode, 0)
            self.assertIn("Refusing to overwrite", install.stderr)


if __name__ == "__main__":
    unittest.main()
