"""XDG paths for config, state, cache, and backups. Never writes outside the user's home."""

from __future__ import annotations

import os
from pathlib import Path


APP = "omarchy-safe-update"


def home() -> Path:
    override = os.environ.get("OSU_HOME")
    if override:
        return Path(override).expanduser()
    return Path(os.environ.get("HOME", str(Path.home()))).expanduser()


def xdg_config_home() -> Path:
    raw = os.environ.get("XDG_CONFIG_HOME")
    return Path(raw).expanduser() if raw else home() / ".config"


def xdg_state_home() -> Path:
    raw = os.environ.get("XDG_STATE_HOME")
    return Path(raw).expanduser() if raw else home() / ".local" / "state"


def xdg_cache_home() -> Path:
    raw = os.environ.get("XDG_CACHE_HOME")
    return Path(raw).expanduser() if raw else home() / ".cache"


def xdg_data_home() -> Path:
    raw = os.environ.get("XDG_DATA_HOME")
    return Path(raw).expanduser() if raw else home() / ".local" / "share"


def config_dir() -> Path:
    return xdg_config_home() / APP


def config_file() -> Path:
    override = os.environ.get("OSU_CONFIG")
    if override:
        return Path(override).expanduser()
    return config_dir() / "config.toml"


def state_dir() -> Path:
    return xdg_state_home() / APP


def cache_dir() -> Path:
    return xdg_cache_home() / APP


def backup_dir() -> Path:
    return state_dir() / "backups"


def status_file() -> Path:
    return state_dir() / "status.json"


def history_file() -> Path:
    return state_dir() / "history.jsonl"


def progress_file() -> Path:
    return state_dir() / "progress.json"


def lock_file() -> Path:
    return state_dir() / "lock"


def cancel_flag() -> Path:
    return state_dir() / "cancel.flag"


def timers_disabled_flag() -> Path:
    return state_dir() / "timers.disabled"


def pkg_cache_dir() -> Path:
    return cache_dir() / "pkg"


def pacman_db_dir() -> Path:
    return cache_dir() / "pacman-db"


def install_root() -> Path:
    return xdg_data_home() / APP


def user_bin() -> Path:
    return home() / ".local" / "bin"


def systemd_user_dir() -> Path:
    return xdg_config_home() / "systemd" / "user"


def plugin_dir() -> Path:
    return xdg_config_home() / "omarchy" / "plugins" / "io.github.il00k.safe-update"


def ensure_private_dir(path: Path) -> Path:
    path.mkdir(parents=True, exist_ok=True)
    os.chmod(path, 0o700)
    return path
