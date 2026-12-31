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
            desktop = home / ".local" / "share" / "applications" / "omarchy-safe-update.desktop"
            icon = home / ".local" / "share" / "icons" / "hicolor" / "scalable" / "apps" / "omarchy-safe-update.svg"
            self.assertTrue(desktop.is_file())
            self.assertTrue(icon.is_file())
            desktop_text = desktop.read_text(encoding="utf-8")
            self.assertIn("Name=Safe Update", desktop_text)
            self.assertIn("GenericName=Omarchy update checker", desktop_text)
            self.assertIn("Categories=System;", desktop_text)
            self.assertNotIn("Categories=System;Settings;", desktop_text)
            self.assertIn(f'Exec="{binary}" window', desktop_text)
            self.assertIn("Terminal=false", desktop_text)
            self.assertIn(str(icon), desktop_text)
            self.assertIn("X-Omarchy-Safe-Update=true", desktop_text)
            hypr = home / ".config" / "hypr"
            hypr.mkdir(parents=True, exist_ok=True)
            (hypr / "hyprland.lua").write_text('require("hypr.bindings")\n', encoding="utf-8")
            again = subprocess.run(["bash", str(ROOT / "install.sh")], env=env, capture_output=True, text=True)
            self.assertEqual(again.returncode, 0, again.stderr + again.stdout)
            lua_rule = hypr / "omarchy-safe-update.lua"
            self.assertTrue(lua_rule.is_file())
            self.assertIn("Omarchy Safe Update", lua_rule.read_text(encoding="utf-8"))
            # omarchy-refresh-hyprland overwrites hyprland.lua, so install never edits it.
            self.assertEqual((hypr / "hyprland.lua").read_text(encoding="utf-8"), 'require("hypr.bindings")\n')
            self.assertIn('require("hypr.omarchy-safe-update")', again.stdout)
            self.assertIn("omarchy-refresh-hyprland", again.stdout)
            self.assertFalse((hypr / "omarchy-safe-update.conf").exists())
            prefix = home / ".local" / "share" / "omarchy-safe-update"
            self.assertFalse((prefix / "waybar").exists())
            # Once the user has added the line, the installer stops asking.
            (hypr / "hyprland.lua").write_text('require("hypr.bindings")\nrequire("hypr.omarchy-safe-update")\n', encoding="utf-8")
            third = subprocess.run(["bash", str(ROOT / "install.sh")], env=env, capture_output=True, text=True)
            self.assertEqual(third.returncode, 0, third.stderr + third.stdout)
            self.assertNotIn("add this line", third.stdout)
            self.assertEqual((hypr / "hyprland.lua").read_text(encoding="utf-8").count('require("hypr.omarchy-safe-update")'), 1)
            menu = subprocess.run([str(binary), "menu"], env=env, input="4\n", capture_output=True, text=True)
            self.assertEqual(menu.returncode, 0, menu.stderr)
            self.assertIn("Not checked yet", menu.stdout)
            self.assertIn("Check now", menu.stdout)
            self.assertIn("Update now", menu.stdout)
            self.assertIn("Settings", menu.stdout)
            status = subprocess.run([str(binary), "status"], env=env, capture_output=True, text=True)
            self.assertEqual(status.returncode, 0, status.stderr)
            self.assertIn("Not checked yet", status.stdout)
            version = subprocess.run([str(binary), "--version"], env=env, capture_output=True, text=True)
            self.assertIn("0.1.0", version.stdout)
            uninstall = subprocess.run(["bash", str(ROOT / "uninstall.sh")], env=env, capture_output=True, text=True)
            self.assertEqual(uninstall.returncode, 0, uninstall.stderr + uninstall.stdout)
            self.assertFalse(binary.exists())
            self.assertFalse(desktop.exists())
            self.assertFalse(icon.exists())
            self.assertFalse((home / ".config" / "hypr" / "omarchy-safe-update.lua").exists())
            self.assertNotIn("omarchy-safe-update", (home / ".config" / "hypr" / "hyprland.lua").read_text(encoding="utf-8"))

    def test_window_rule_follows_symlinked_hyprland_config(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp) / "home"
            hypr = home / ".config" / "hypr"
            hypr.mkdir(parents=True)
            real = home / "dotfiles" / "hyprland.lua"
            real.parent.mkdir()
            real.write_text('require("hypr.bindings")\n', encoding="utf-8")
            (hypr / "hyprland.lua").symlink_to(real)
            env = os.environ.copy()
            env.update(
                {
                    "HOME": str(home),
                    "XDG_CONFIG_HOME": str(home / ".config"),
                    "XDG_STATE_HOME": str(home / ".local" / "state"),
                    "XDG_CACHE_HOME": str(home / ".cache"),
                    "XDG_DATA_HOME": str(home / ".local" / "share"),
                    "OSU_SKIP_SYSTEMCTL": "1",
                }
            )
            install = subprocess.run(["bash", str(ROOT / "install.sh")], env=env, capture_output=True, text=True)
            self.assertEqual(install.returncode, 0, install.stderr + install.stdout)
            self.assertTrue((hypr / "hyprland.lua").is_symlink())
            self.assertEqual(real.read_text(encoding="utf-8"), 'require("hypr.bindings")\n')
            # The user adds the line to their real file; uninstall drops it there.
            real.write_text('require("hypr.bindings")\nrequire("hypr.omarchy-safe-update")\n', encoding="utf-8")
            uninstall = subprocess.run(["bash", str(ROOT / "uninstall.sh")], env=env, capture_output=True, text=True)
            self.assertEqual(uninstall.returncode, 0, uninstall.stderr + uninstall.stdout)
            self.assertTrue((hypr / "hyprland.lua").is_symlink())
            leftover = real.read_text(encoding="utf-8")
            self.assertIn('require("hypr.bindings")', leftover)
            self.assertNotIn("omarchy-safe-update", leftover)

    def test_install_refuses_unowned_window_rule_files(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp) / "home"
            hypr = home / ".config" / "hypr"
            hypr.mkdir(parents=True)
            foreign = hypr / "omarchy-safe-update.conf"
            foreign.write_text("keep me\n", encoding="utf-8")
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
            # The .conf rule is no longer written, so a foreign one is left alone.
            self.assertEqual(install.returncode, 0, install.stderr + install.stdout)
            self.assertEqual(foreign.read_text(encoding="utf-8"), "keep me\n")
            (hypr / "omarchy-safe-update.lua").unlink()
            target = home / "foreign.lua"
            target.write_text("keep link\n", encoding="utf-8")
            link = hypr / "omarchy-safe-update.lua"
            link.symlink_to(target)
            install = subprocess.run(["bash", str(ROOT / "install.sh")], env=env, capture_output=True, text=True)
            self.assertNotEqual(install.returncode, 0)
            self.assertTrue(link.is_symlink())
            self.assertEqual(target.read_text(encoding="utf-8"), "keep link\n")

    def test_uninstall_keeps_hyprland_config_when_end_marker_is_missing(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp) / "home"
            hypr = home / ".config" / "hypr"
            hypr.mkdir(parents=True)
            main = hypr / "hyprland.lua"
            main.write_text(
                'require("hypr.bindings")\n-- keep hypr.omarchy-safe-update note\n-- BEGIN omarchy-safe-update\nrequire("hypr.omarchy-safe-update")\nrequire("hypr.looknfeel")\n',
                encoding="utf-8",
            )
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
            uninstall = subprocess.run(["bash", str(ROOT / "uninstall.sh")], env=env, capture_output=True, text=True)
            self.assertEqual(uninstall.returncode, 0, uninstall.stderr + uninstall.stdout)
            leftover = main.read_text(encoding="utf-8")
            self.assertIn('require("hypr.looknfeel")', leftover)
            self.assertIn("keep hypr.omarchy-safe-update note", leftover)
            self.assertNotIn('require("hypr.omarchy-safe-update")', leftover)

    def _uninstall(self, home: Path) -> subprocess.CompletedProcess:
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
        return subprocess.run(["bash", str(ROOT / "uninstall.sh")], env=env, capture_output=True, text=True)

    def test_uninstall_matches_require_variants_and_keeps_comments(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp) / "home"
            hypr = home / ".config" / "hypr"
            hypr.mkdir(parents=True)
            main = hypr / "hyprland.lua"
            main.write_text(
                "require('hypr.omarchy-safe-update')\n"
                'require("hypr.omarchy-safe-update"); -- float the window\n'
                '-- require("hypr.omarchy-safe-update")\n'
                'require("hypr.bindings")\n',
                encoding="utf-8",
            )
            done = self._uninstall(home)
            self.assertEqual(done.returncode, 0, done.stderr + done.stdout)
            self.assertEqual(main.read_text(encoding="utf-8"), '-- require("hypr.omarchy-safe-update")\nrequire("hypr.bindings")\n')

    def test_uninstall_keeps_the_require_line_when_the_rule_file_is_foreign(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp) / "home"
            hypr = home / ".config" / "hypr"
            hypr.mkdir(parents=True)
            (hypr / "omarchy-safe-update.lua").write_text("-- mine\n", encoding="utf-8")
            main = hypr / "hyprland.lua"
            main.write_text('require("hypr.omarchy-safe-update")\n', encoding="utf-8")
            done = self._uninstall(home)
            self.assertEqual(done.returncode, 0, done.stderr + done.stdout)
            self.assertEqual(main.read_text(encoding="utf-8"), 'require("hypr.omarchy-safe-update")\n')
            self.assertTrue((hypr / "omarchy-safe-update.lua").exists())

    def test_uninstall_removes_the_legacy_conf_rule_and_block(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp) / "home"
            hypr = home / ".config" / "hypr"
            hypr.mkdir(parents=True)
            conf_rule = hypr / "omarchy-safe-update.conf"
            conf_rule.write_text("# Managed by omarchy-safe-update. Do not edit; reinstall to restore.\n", encoding="utf-8")
            conf_main = hypr / "hyprland.conf"
            conf_main.write_text(
                f"source = keep.conf\n# BEGIN omarchy-safe-update\nsource = {conf_rule}\n# END omarchy-safe-update\n",
                encoding="utf-8",
            )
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
            uninstall = subprocess.run(["bash", str(ROOT / "uninstall.sh")], env=env, capture_output=True, text=True)
            self.assertEqual(uninstall.returncode, 0, uninstall.stderr + uninstall.stdout)
            self.assertFalse(conf_rule.exists())
            self.assertEqual(conf_main.read_text(encoding="utf-8"), "source = keep.conf\n")

    def test_first_install_rescans_then_enables_widget(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp) / "home"
            bindir = home / "bin"
            bindir.mkdir(parents=True)
            (home / ".config" / "omarchy").mkdir(parents=True)
            state = home / "plugin-state"
            state.write_text("unknown\n", encoding="utf-8")
            omarchy = bindir / "omarchy"
            omarchy.write_text(
                """#!/bin/sh
state="$HOME/plugin-state"
if [ "$1" = plugin ] && [ "$2" = enable ]; then
  if [ "$(cat "$state")" = unknown ]; then
    echo "omarchy-plugin-enable: plugin '$3' is not known; run: omarchy-shell shell rescanPlugins" >&2
    exit 1
  fi
  echo enabled > "$state"
  echo "Enabled $3"
  exit 0
fi
if [ "$1" = plugin ] && [ "$2" = list ]; then
  if [ "$(cat "$state")" = enabled ]; then
    echo '[{"id":"io.github.il00k.safe-update","enabled":true}]'
  else
    echo '[{"id":"io.github.il00k.safe-update","enabled":false}]'
  fi
  exit 0
fi
echo "unexpected omarchy args: $*" >&2
exit 1
""",
                encoding="utf-8",
            )
            omarchy.chmod(0o755)
            shell = bindir / "omarchy-shell"
            shell.write_text(
                """#!/bin/sh
if [ "$1" = shell ] && [ "$2" = rescanPlugins ]; then
  echo known > "$HOME/plugin-state"
  exit 0
fi
echo "unexpected omarchy-shell args: $*" >&2
exit 1
""",
                encoding="utf-8",
            )
            shell.chmod(0o755)
            env = os.environ.copy()
            env.update(
                {
                    "HOME": str(home),
                    "XDG_CONFIG_HOME": str(home / ".config"),
                    "XDG_STATE_HOME": str(home / ".local" / "state"),
                    "XDG_DATA_HOME": str(home / ".local" / "share"),
                    "OSU_SKIP_SYSTEMCTL": "1",
                    "PATH": f"{bindir}:{home / '.local' / 'bin'}:{env.get('PATH', '')}",
                }
            )
            install = subprocess.run(["bash", str(ROOT / "install.sh")], env=env, capture_output=True, text=True)
            self.assertEqual(install.returncode, 0, install.stderr + install.stdout)
            self.assertEqual(state.read_text(encoding="utf-8").strip(), "enabled")
            self.assertIn("Enabled the Safe Update bar widget.", install.stdout)

    def test_install_reports_widget_enable_failure(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp) / "home"
            bindir = home / "bin"
            bindir.mkdir(parents=True)
            (home / ".config" / "omarchy").mkdir(parents=True)
            omarchy = bindir / "omarchy"
            omarchy.write_text(
                """#!/bin/sh
echo "omarchy-plugin-enable: plugin is not known; run: omarchy-shell shell rescanPlugins" >&2
exit 1
""",
                encoding="utf-8",
            )
            omarchy.chmod(0o755)
            shell = bindir / "omarchy-shell"
            shell.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
            shell.chmod(0o755)
            env = os.environ.copy()
            env.update(
                {
                    "HOME": str(home),
                    "XDG_CONFIG_HOME": str(home / ".config"),
                    "XDG_STATE_HOME": str(home / ".local" / "state"),
                    "XDG_DATA_HOME": str(home / ".local" / "share"),
                    "OSU_SKIP_SYSTEMCTL": "1",
                    "PATH": f"{bindir}:{env.get('PATH', '')}",
                }
            )
            install = subprocess.run(["bash", str(ROOT / "install.sh")], env=env, capture_output=True, text=True)
            self.assertNotEqual(install.returncode, 0)
            self.assertIn("not known", install.stderr)
            self.assertIn("bar widget was not enabled", install.stderr)
            self.assertTrue((home / ".local" / "bin" / "omarchy-safe-update").is_symlink())

    def test_install_does_not_write_through_desktop_symlink(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp) / "home"
            apps = home / ".local" / "share" / "applications"
            apps.mkdir(parents=True)
            target = home / "foreign.desktop"
            target.write_text("omarchy-safe-update\nkeep me\n", encoding="utf-8")
            desktop = apps / "omarchy-safe-update.desktop"
            desktop.symlink_to(target)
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
            self.assertEqual(install.returncode, 0, install.stderr + install.stdout)
            self.assertEqual(target.read_text(encoding="utf-8"), "omarchy-safe-update\nkeep me\n")
            self.assertFalse(desktop.is_symlink())
            self.assertIn("Name=Safe Update", desktop.read_text(encoding="utf-8"))

    def test_menu_relaunch_uses_the_installed_command(self) -> None:
        sys.path.insert(0, str(ROOT / "lib"))
        from osu.menu import installed_command

        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp) / "home"
            bindir = home / ".local" / "bin"
            bindir.mkdir(parents=True)
            command = bindir / "omarchy-safe-update"
            command.write_text("#!/bin/sh\n", encoding="utf-8")
            old_home = os.environ.get("HOME")
            old_osu = os.environ.get("OSU_HOME")
            os.environ["HOME"] = str(home)
            os.environ["OSU_HOME"] = str(home)
            try:
                self.assertEqual(installed_command(), str(command))
            finally:
                if old_home is None:
                    os.environ.pop("HOME", None)
                else:
                    os.environ["HOME"] = old_home
                if old_osu is None:
                    os.environ.pop("OSU_HOME", None)
                else:
                    os.environ["OSU_HOME"] = old_osu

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
