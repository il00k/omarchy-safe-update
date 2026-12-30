"""Optional OmaKeel pre-update check. Missing OmaKeel is not an error."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Callable

from osu.paths import home, xdg_state_home
from osu.runner import Result, run, which

Runner = Callable[..., Result]


def find_scanner() -> Path | None:
    override = __import__("os").environ.get("OSU_OMAKEEL")
    if override:
        path = Path(override)
        return path if path.is_file() else None
    found = which("omakeel-scan")
    if found:
        return Path(found)
    plugin = home() / ".config" / "omarchy" / "plugins" / "io.github.il00k.omakeel" / "bin" / "omakeel-scan"
    if plugin.is_file():
        return plugin
    return None


def latest_path() -> Path:
    return xdg_state_home() / "omakeel" / "latest.json"


def pre_update_check(cfg: dict[str, Any], runner: Runner = run) -> dict[str, Any]:
    result: dict[str, Any] = {
        "installed": False,
        "ran": False,
        "urgent": 0,
        "warning": 0,
        "blocked": False,
        "detail": "OmaKeel is not installed.",
    }
    if not cfg.get("omakeel", {}).get("enabled", True):
        result["detail"] = "OmaKeel checks are turned off."
        return result
    scanner = find_scanner()
    if scanner is None:
        return result
    result["installed"] = True
    scan = runner(["python3", str(scanner), "scan"], timeout=180)
    result["ran"] = scan.returncode in {0, 1}
    payload = None
    path = latest_path()
    if path.is_file() and not path.is_symlink():
        try:
            payload = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            payload = None
    if not isinstance(payload, dict):
        result["detail"] = "OmaKeel ran, but its last scan could not be read."
        return result
    summary = payload.get("summary") if isinstance(payload.get("summary"), dict) else {}
    urgent = int(summary.get("urgent") or 0)
    warning = int(summary.get("warning") or 0)
    result["urgent"] = urgent
    result["warning"] = warning
    if urgent:
        result["detail"] = f"OmaKeel found {urgent} urgent security finding(s)."
        if cfg.get("omakeel", {}).get("block_on_urgent", True):
            result["blocked"] = True
    elif warning:
        result["detail"] = f"OmaKeel found {warning} warning(s). Review them before updating."
    else:
        result["detail"] = "OmaKeel found nothing urgent."
    return result
