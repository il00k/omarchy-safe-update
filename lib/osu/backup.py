"""Back up ~/.config before an update. Backups stay readable only by this user."""

from __future__ import annotations

import os
import shutil
import tarfile
import tempfile
from datetime import datetime, timezone
from pathlib import Path

from osu.paths import backup_dir, ensure_private_dir, xdg_config_home


def _safe_members(tar: tarfile.TarFile, dest: Path) -> list[tarfile.TarInfo]:
    dest = dest.resolve()
    safe = []
    for member in tar.getmembers():
        target = (dest / member.name).resolve()
        if not str(target).startswith(str(dest) + os.sep) and target != dest:
            raise OSError(f"refusing path traversal in backup: {member.name}")
        if member.issym() or member.islnk():
            continue
        safe.append(member)
    return safe


def create_backup() -> tuple[str, Path]:
    ensure_private_dir(backup_dir())
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    archive = backup_dir() / f"config-{stamp}.tar.gz"
    config_root = xdg_config_home()
    if not config_root.is_dir():
        raise OSError(f"config folder is missing: {config_root}")
    with tarfile.open(archive, "w:gz") as tar:
        tar.add(config_root, arcname="config", recursive=True)
    os.chmod(archive, 0o600)
    with tarfile.open(archive, "r:gz") as tar:
        names = tar.getnames()
    if "config" not in names and not any(name.startswith("config/") for name in names):
        raise OSError("backup archive did not contain the config folder")
    return stamp, archive


def list_backups() -> list[Path]:
    folder = backup_dir()
    if not folder.is_dir():
        return []
    return sorted(folder.glob("config-*.tar.gz"), reverse=True)


def prune_backups(keep: int) -> None:
    archives = list_backups()
    for old in archives[keep:]:
        try:
            old.unlink()
        except OSError:
            pass


def latest_backup() -> Path | None:
    archives = list_backups()
    return archives[0] if archives else None


def restore_config(archive: Path, destination: Path | None = None) -> None:
    dest_root = destination or xdg_config_home()
    if archive.is_symlink() or not archive.is_file():
        raise OSError("backup archive is missing")
    dest_root.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="osu-restore-") as tmp:
        tmp_path = Path(tmp)
        with tarfile.open(archive, "r:gz") as tar:
            members = _safe_members(tar, tmp_path)
            tar.extractall(tmp_path, members=members)
        source = tmp_path / "config"
        if not source.is_dir():
            raise OSError("backup archive did not contain the config folder")
        for item in source.iterdir():
            target = dest_root / item.name
            if item.is_dir():
                if target.exists():
                    shutil.rmtree(target)
                shutil.copytree(item, target, symlinks=False)
            else:
                shutil.copy2(item, target)
