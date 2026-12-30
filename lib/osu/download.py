"""Download packages into a private cache and let pacman verify signatures."""

from __future__ import annotations

import os
import shutil
from pathlib import Path
from typing import Callable

from osu.paths import cache_dir, ensure_private_dir, pacman_db_dir, pkg_cache_dir
from osu.runner import Result, run, which

Runner = Callable[..., Result]


def _write_private_conf(db_dir: Path, cache: Path) -> Path:
    conf = cache_dir() / "pacman.conf"
    source = Path("/etc/pacman.conf")
    if source.is_file():
        text = source.read_text(encoding="utf-8")
    else:
        text = "[options]\nArchitecture = auto\nSigLevel = Required DatabaseOptional\n"
    # Keep the user's mirrors and signature policy. Point DB and cache at user dirs.
    lines = []
    for line in text.splitlines():
        stripped = line.strip()
        if stripped.startswith("DBPath") or stripped.startswith("CacheDir"):
            continue
        lines.append(line)
    body = "\n".join(lines) + f"\nDBPath = {db_dir}\nCacheDir = {cache}\n"
    conf.write_text(body, encoding="utf-8")
    os.chmod(conf, 0o600)
    return conf


def download_system(packages: list[str], runner: Runner = run, dry_run: bool = False) -> tuple[bool, str]:
    if not packages:
        return True, "nothing to download"
    if dry_run:
        return True, f"dry-run: would download {len(packages)} package(s) into the private cache"
    if os.environ.get("OSU_DOWNLOAD"):
        result = runner([os.environ["OSU_DOWNLOAD"]], timeout=600)
        if result.ok:
            return True, "downloaded updates into the private cache"
        return False, result.stderr.strip() or "download failed"
    if not which("pacman") or not which("fakeroot"):
        return False, "pacman and fakeroot are required to download updates safely"
    db_dir = ensure_private_dir(pacman_db_dir())
    cache = ensure_private_dir(pkg_cache_dir())
    local = db_dir / "local"
    if not local.exists() and Path("/var/lib/pacman/local").is_dir():
        shutil.copytree("/var/lib/pacman/local", local, dirs_exist_ok=True)
    conf = _write_private_conf(db_dir, cache)
    sync = runner(
        ["fakeroot", "pacman", "-Sy", "--noconfirm", "--config", str(conf), "--dbpath", str(db_dir)],
        timeout=180,
    )
    if not sync.ok:
        return False, sync.stderr.strip() or "could not refresh the private package list"
    names = [line.split()[0] for line in packages]
    fetch = runner(
        [
            "fakeroot",
            "pacman",
            "-Sw",
            "--noconfirm",
            "--cachedir",
            str(cache),
            "--config",
            str(conf),
            "--dbpath",
            str(db_dir),
            *names,
        ],
        timeout=1800,
    )
    if not fetch.ok:
        return False, fetch.stderr.strip() or "package download failed"
    # pacman verifies signatures while downloading when SigLevel requires it.
    return True, f"downloaded {len(names)} package(s); signatures checked by pacman"
