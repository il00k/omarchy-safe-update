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
            modes = {
                member.name: member.mode & 0o777
                for member in members
                if member.isdir() or member.isfile()
            }
            tar.extractall(tmp_path, members=members)
        source = tmp_path / "config"
        if not source.is_dir():
            raise OSError("backup archive did not contain the config folder")
        dest_root = dest_root.resolve()
        _restore_tree(source, dest_root, modes)
        root_mode = modes.get("config", 0o700)
        os.chmod(dest_root, root_mode)


def _inside(root: Path, path: Path) -> bool:
    try:
        path.resolve().relative_to(root)
        return True
    except ValueError:
        return False


def _prepare_parent(dest_root: Path, target: Path) -> None:
    current = dest_root
    for part in target.relative_to(dest_root).parts[:-1]:
        current = current / part
        if current.is_symlink() or current.is_file():
            current.unlink()
        current.mkdir(exist_ok=True)
        if not _inside(dest_root, current):
            raise OSError(f"refusing to restore outside the config folder: {target}")


def _restore_tree(source: Path, dest_root: Path, modes: dict[str, int]) -> None:
    for item in sorted(source.rglob("*")):
        relative = item.relative_to(source)
        target = dest_root / relative
        archive_name = f"config/{relative.as_posix()}"
        _prepare_parent(dest_root, target)
        if not _inside(dest_root, target.parent):
            raise OSError(f"refusing to restore outside the config folder: {relative}")
        if item.is_dir():
            if target.is_symlink() or target.is_file():
                target.unlink()
            target.mkdir(exist_ok=True)
            # Keep the directory writable until its children are restored.
            os.chmod(target, 0o700)
            continue
        if not item.is_file():
            continue
        if target.is_symlink() or target.is_file():
            target.unlink()
        elif target.is_dir():
            shutil.rmtree(target)
        shutil.copy2(item, target, follow_symlinks=False)
        os.chmod(target, modes.get(archive_name, 0o600))
    # Parents created on the way to a file also need the backup mode.
    for item in sorted(source.rglob("*")):
        if not item.is_dir():
            continue
        relative = item.relative_to(source)
        target = dest_root / relative
        if target.is_dir() and not target.is_symlink():
            os.chmod(target, modes.get(f"config/{relative.as_posix()}", 0o700))
