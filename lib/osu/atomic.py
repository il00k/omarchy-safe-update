"""Atomic private file writes that refuse to follow a symlink at the destination."""

from __future__ import annotations

import json
import os
import tempfile
from pathlib import Path
from typing import Any


def _reject_symlink(path: Path) -> None:
    if path.is_symlink():
        raise OSError(f"refusing to write through symlink: {path}")


def write_bytes(path: Path, data: bytes, mode: int = 0o600) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    _reject_symlink(path)
    fd, tmp_name = tempfile.mkstemp(prefix=f".{path.name}.", dir=str(path.parent))
    tmp_path = Path(tmp_name)
    try:
        with os.fdopen(fd, "wb") as handle:
            handle.write(data)
            handle.flush()
            os.fsync(handle.fileno())
        os.chmod(tmp_path, mode)
        os.replace(tmp_path, path)
    except BaseException:
        try:
            tmp_path.unlink(missing_ok=True)
        except OSError:
            pass
        raise


def write_text(path: Path, text: str, mode: int = 0o600) -> None:
    write_bytes(path, text.encode("utf-8"), mode=mode)


def write_json(path: Path, payload: Any, mode: int = 0o600) -> None:
    write_text(path, json.dumps(payload, indent=2, sort_keys=True) + "\n", mode=mode)


def read_json(path: Path, default: Any = None) -> Any:
    if not path.is_file() or path.is_symlink():
        return default
    try:
        # O_NOFOLLOW closes the gap between the symlink check and the open.
        fd = os.open(path, os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0))
        with os.fdopen(fd, "r", encoding="utf-8") as handle:
            return json.load(handle)
    except (OSError, ValueError):
        return default
