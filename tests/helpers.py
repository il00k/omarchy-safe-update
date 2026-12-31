from __future__ import annotations

import os
import platform
import subprocess
import tempfile
from pathlib import Path
from unittest import mock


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

    def __enter__(self) -> "TempHome":
        mapping = {
            "HOME": str(self.home),
            "OSU_HOME": str(self.home),
            "XDG_CONFIG_HOME": str(self.home / ".config"),
            "XDG_STATE_HOME": str(self.home / ".local" / "state"),
            "XDG_CACHE_HOME": str(self.home / ".cache"),
            "XDG_DATA_HOME": str(self.home / ".local" / "share"),
            "OSU_SKIP_SYSTEMCTL": "1",
            "OSU_METERED": "0",
            "OSU_POWER_SUPPLY_DIR": str(self.root / "power"),
            "OSU_DISK_PATH": str(self.root),
            # Host-independent defaults for the safety gates. Tests that need
            # a lock, a snapper config, or a pacnew file create them here.
            "OSU_ETC_DIR": str(self.root / "etc"),
            "OSU_MODULES_DIR": str(self.root / "modules"),
        }
        (self.root / "etc").mkdir()
        (self.root / "modules" / platform.release()).mkdir(parents=True)
        # The temp folder may sit on a small tmpfs; disk tests patch this lower.
        self._patch("osu.conditions.disk_free_gb", return_value=500.0)
        self._safety_gate_patches()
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

        def update_script() -> str | None:
            return str(self.omarchy_update) if self.omarchy_update is not None else None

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
        self._patch("osu.snapshot.omarchy_update_script", side_effect=update_script)
        self._patch("osu.snapshot.SNAPPER_CONFIG_DIR", self.root / "snapper-configs")
        self._patch("osu.snapshot.HOOK_DIRS", (self.root / "usr-alpm-hooks", self.root / "alpm-hooks"))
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
