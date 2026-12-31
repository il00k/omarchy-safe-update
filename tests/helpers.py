from __future__ import annotations

import os
import platform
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

    def __enter__(self) -> "TempHome":
        mapping = {
            "HOME": str(self.home),
            "OSU_HOME": str(self.home),
            "XDG_CONFIG_HOME": str(self.home / ".config"),
            "XDG_STATE_HOME": str(self.home / ".local" / "state"),
            "XDG_CACHE_HOME": str(self.home / ".cache"),
            "XDG_DATA_HOME": str(self.home / ".local" / "share"),
            "OSU_SKIP_NEWS": "1",
            "OSU_SKIP_SYSTEMCTL": "1",
            "OSU_METERED": "0",
            "OSU_POWER_SUPPLY_DIR": str(self.root / "power"),
            "OSU_DISK_PATH": str(self.root),
            # Host-independent defaults for the safety gates. Tests that need
            # a lock, a snapper config, or a pacnew file create them here.
            "OSU_PACMAN_LOCK": str(self.root / "db.lck"),
            "OSU_ETC_DIR": str(self.root / "etc"),
            "OSU_SNAPPER_CONFIG_DIR": str(self.root / "snapper-configs"),
            "OSU_ALPM_HOOK_DIRS": str(self.root / "alpm-hooks"),
            "OSU_MODULES_DIR": str(self.root / "modules"),
        }
        (self.root / "etc").mkdir()
        (self.root / "modules" / platform.release()).mkdir(parents=True)
        # The temp folder may sit on a small tmpfs; disk tests patch this lower.
        self._disk = mock.patch("osu.conditions.disk_free_gb", return_value=500.0)
        self._disk.start()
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

    def __exit__(self, *args: object) -> None:
        self._disk.stop()
        for key, value in self._old.items():
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value
        self._tmp.cleanup()
