from __future__ import annotations

import os
import platform
import subprocess
import tempfile
from pathlib import Path
from unittest import mock


# Check command name -> the osu.check constant that holds its argv.
CHECK_COMMANDS = {
    "checkupdates": "CHECKUPDATES_ARGV",
    "aur": "AUR_HELPERS",
    "mise": "MISE_ARGV",
    "flatpak": "FLATPAK_ARGV",
    "snap": "SNAP_ARGV",
    "firmware": "FIRMWARE_ARGV",
    "orphans": "ORPHAN_ARGV",
}


class TempHome:
    def __init__(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        self.home = self.root / "home"
        self.home.mkdir()
        (self.home / ".config").mkdir()
        (self.home / ".local" / "state").mkdir(parents=True)
        (self.home / ".cache").mkdir()
        (self.home / ".local" / "share").mkdir(parents=True)
        self._old = {}
        self._patches: list = []
        # Test doubles for the safety gates. Production code reads none of
        # these from the environment; TempHome patches the modules instead.
        self.omarchy_update: Path | None = None
        self.download_cmd: Path | None = None
        self.news_fetcher = None
        self.interactive = True
        self.checks: dict[str, Path] = {}

    def __enter__(self) -> "TempHome":
        mapping = {
            "HOME": str(self.home),
            "OSU_HOME": str(self.home),
            "XDG_CONFIG_HOME": str(self.home / ".config"),
            "XDG_STATE_HOME": str(self.home / ".local" / "state"),
            "XDG_CACHE_HOME": str(self.home / ".cache"),
            "XDG_DATA_HOME": str(self.home / ".local" / "share"),
            "OSU_SKIP_SYSTEMCTL": "1",
        }
        (self.root / "etc").mkdir()
        (self.root / "modules" / platform.release()).mkdir(parents=True)
        (self.root / "modules" / platform.release() / "modules.builtin").write_text("", encoding="utf-8")
        # The temp folder may sit on a small tmpfs; disk tests patch this lower.
        self._patch("osu.conditions.disk_free_gb", return_value=500.0)
        self._safety_gate_patches()
        # No update check reaches the host's real tools unless a test asks for one.
        for name in CHECK_COMMANDS:
            self.use_check(name, self.root / "missing" / name)
        self.checks.clear()
        # Host-independent defaults for the wait conditions and health scans.
        # Tests that need a battery, a metered network, or a pacnew file
        # change these files, or call set_metered().
        self.nmcli = self.root / "nmcli"
        self.set_metered("no")
        self._patch("osu.conditions.NMCLI_ARGV", (str(self.nmcli),))
        self._patch("osu.conditions.POWER_SUPPLY_DIR", self.root / "power")
        self._patch("osu.preflight.DISK_PATH", str(self.root))
        self._patch("osu.health.ETC_DIR", self.root / "etc")
        self._patch("osu.health.MODULES_DIR", self.root / "modules")
        power = self.root / "power"
        power.mkdir()
        mains = power / "AC"
        mains.mkdir()
        (mains / "type").write_text("Mains\n", encoding="utf-8")
        (mains / "online").write_text("1\n", encoding="utf-8")
        for key, value in mapping.items():
            self._old[key] = os.environ.get(key)
            os.environ[key] = value
        return self

    def set_metered(self, *values: str) -> Path:
        """Make the fake nmcli report one GENERAL.METERED line per value."""
        body = "".join(f"echo 'GENERAL.METERED: {value}'\n" for value in values)
        self.nmcli.write_text("#!/bin/sh\n" + body, encoding="utf-8")
        self.nmcli.chmod(0o755)
        return self.nmcli

    def use_check(self, name: str, path: Path | str) -> Path:
        """Make one update check run the script at path instead of the real tool."""
        command = Path(path)
        argv = (str(command),)
        self._patch(f"osu.check.{CHECK_COMMANDS[name]}", (argv,) if name == "aur" else argv)
        self.checks[name] = command
        return command

    def _patch(self, target: str, *args, **kwargs):
        patcher = mock.patch(target, *args, **kwargs)
        patcher.start()
        self._patches.append(patcher)
        return patcher

    def _safety_gate_patches(self) -> None:
        from osu import download, flow, news
        from osu.runner import run

        real_download = download.download_system
        real_categories = flow._run_separate_category_updates

        def update_argv() -> list[str]:
            if self.omarchy_update is not None:
                return [str(self.omarchy_update)]
            return list(flow.OMARCHY_UPDATE_ARGV)

        def categories(cfg, *, dry_run):
            # A mocked omarchy update never goes on to update host Flatpaks or Snaps.
            if self.omarchy_update is not None:
                return True, ""
            return real_categories(cfg, dry_run=dry_run)

        def download_system(packages, runner=None, dry_run=False):
            if self.download_cmd is None:
                return real_download(packages, runner=runner or run, dry_run=dry_run)
            if not packages:
                return True, "nothing to download"
            if dry_run:
                return True, "dry-run: would run the mocked download command"
            done = subprocess.run([str(self.download_cmd)], capture_output=True, text=True, check=False)
            return (done.returncode == 0, "downloaded updates" if done.returncode == 0 else "download failed")

        def arch_news(last_update, acknowledged):
            if self.news_fetcher is None:
                return {"arch_news_items": [], "arch_news_blocking": False, "arch_news_offline": False, "arch_news_warning": ""}
            return news.gate(last_update=last_update, acknowledged=acknowledged, fetcher=self.news_fetcher)

        self._patch("osu.flow.omarchy_update_argv", side_effect=update_argv)
        self._patch("osu.flow._run_separate_category_updates", side_effect=categories)
        self._patch("osu.flow._interactive_terminal", side_effect=lambda: self.interactive)
        # Every host path the snapshot check, log reading, lock check and
        # reboot check would read is moved into the temp root.
        self._patch("osu.snapshot.SNAPPER_CONFIG_DIR", self.root / "snapper-configs")
        self._patch("osu.snapshot.SNAPPER", str(self.root / "missing" / "snapper"))
        self._patch("osu.snapshot.SNAPSHOTS_DIR", self.root / "snapshots")
        self._patch("osu.snapshot.BOOT_STORE", self.root / "boot-store")
        self._patch("osu.snapshot.SYSTEMD_BOOT_MARKER", self.root / "missing" / "20-omarchy-boot")
        self._patch("osu.updatelog.OMARCHY_UPDATE_LOG", self.root / "omarchy-update.log")
        self._patch("osu.updatelog.PACMAN_LOG", self.root / "pacman.log")
        self._patch("osu.preflight.FREE_SPACE_COMMAND", str(self.root / "missing" / "free-space"))
        self._patch("osu.preflight.update_lock_paths", side_effect=lambda: [self.root / "run" / "omarchy-update.lock"])
        self.pacman_qo = self.root / "pacman-qo"
        self.pacman_qo.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
        self.pacman_qo.chmod(0o755)
        self._patch("osu.health.PACMAN", str(self.pacman_qo))
        (self.root / "proc").mkdir()
        self._patch("osu.health.PROC_DIR", self.root / "proc")
        self._patch("osu.recovery.PACMAN_LOCK", self.root / "db.lck")
        self._patch("osu.download.download_system", side_effect=download_system)
        self._patch("osu.check.arch_news", side_effect=arch_news)

    def __exit__(self, *args: object) -> None:
        for patcher in reversed(self._patches):
            patcher.stop()
        for key, value in self._old.items():
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value
        self._tmp.cleanup()
