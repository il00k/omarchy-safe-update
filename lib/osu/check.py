"""Look for pending updates without changing the installed system."""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any, Callable
from datetime import datetime

from osu import news, risk
from osu.paths import home
from osu.runner import Result, run, which
from osu.validate import valid_name

Runner = Callable[..., Result]

def _lines(text: str) -> list[str]:
    return [line.strip() for line in text.splitlines() if line.strip()]


def check_system(runner: Runner = run) -> tuple[list[str], str | None]:
    cmd = os.environ.get("OSU_CHECKUPDATES")
    argv = [cmd] if cmd else (["checkupdates", "--nocolor"] if which("checkupdates") else None)
    if argv is None:
        return [], "checkupdates is not installed (package: pacman-contrib)"
    result = runner(argv, timeout=120)
    if result.returncode == 2:
        return [], None
    if result.returncode != 0:
        return [], result.stderr.strip() or "could not check for system updates"
    packages = []
    for line in _lines(result.stdout):
        name = line.split()[0]
        if valid_name(name) or name.replace("-", "").replace("_", "").isalnum():
            packages.append(line)
    return packages, None


def check_aur(runner: Runner = run) -> list[str]:
    helper = "yay" if which("yay") else ("paru" if which("paru") else None)
    override = os.environ.get("OSU_AUR_CHECK")
    if override:
        helper_argv = [override]
    elif helper:
        helper_argv = [helper, "-Qua"]
    else:
        return []
    result = runner(helper_argv, timeout=60)
    if result.returncode not in {0, 1}:
        return []
    return _lines(result.stdout)


def check_mise(runner: Runner = run) -> list[str]:
    override = os.environ.get("OSU_MISE_CHECK")
    if override:
        argv = [override]
    elif which("mise"):
        argv = ["mise", "outdated"]
    else:
        return []
    result = runner(argv, timeout=60)
    if not result.ok and not result.stdout.strip():
        return []
    pending = []
    for line in _lines(result.stdout):
        lower = line.lower()
        if "up to date" in lower or lower.startswith("tool ") or lower.startswith("name "):
            continue
        pending.append(line)
    return pending


def check_flatpak(runner: Runner = run) -> list[str]:
    if os.environ.get("OSU_FLATPAK_CHECK"):
        argv = [os.environ["OSU_FLATPAK_CHECK"]]
    elif which("flatpak"):
        argv = ["flatpak", "remote-ls", "--updates", "--columns=application,version"]
    else:
        return []
    result = runner(argv, timeout=60)
    if not result.ok:
        return []
    return _lines(result.stdout)


def check_snap(runner: Runner = run) -> list[str]:
    if os.environ.get("OSU_SNAP_CHECK"):
        argv = [os.environ["OSU_SNAP_CHECK"]]
    elif which("snap"):
        argv = ["snap", "refresh", "--list"]
    else:
        return []
    result = runner(argv, timeout=60)
    if result.returncode not in {0, 1}:
        return []
    lines = _lines(result.stdout)
    if lines and lines[0].lower().startswith("name"):
        lines = lines[1:]
    if lines and "all snaps up to date" in lines[0].lower():
        return []
    return lines


def check_firmware(runner: Runner = run) -> list[str]:
    if os.environ.get("OSU_FIRMWARE_CHECK"):
        argv = [os.environ["OSU_FIRMWARE_CHECK"]]
    elif which("fwupdmgr"):
        argv = ["fwupdmgr", "get-updates", "--json"]
    else:
        return []
    result = runner(argv, timeout=60)
    if not result.stdout.strip():
        return []
    try:
        payload = json.loads(result.stdout)
    except json.JSONDecodeError:
        return _lines(result.stdout)
    devices = payload.get("Devices") if isinstance(payload, dict) else None
    if not isinstance(devices, list):
        return []
    found = []
    for device in devices:
        if not isinstance(device, dict):
            continue
        name = str(device.get("Name") or device.get("DeviceId") or "firmware")
        found.append(name)
    return found


def check_plugins(runner: Runner = run) -> list[str]:
    plugins = home() / ".config" / "omarchy" / "plugins"
    if not plugins.is_dir():
        return []
    found = []
    for entry in sorted(plugins.iterdir()):
        if not entry.is_dir() or not (entry / ".git").exists():
            continue
        fetch = runner(["git", "-C", str(entry), "fetch", "--quiet", "origin"], timeout=30)
        if not fetch.ok:
            continue
        current = runner(["git", "-C", str(entry), "rev-parse", "HEAD"], timeout=10)
        incoming = runner(["git", "-C", str(entry), "rev-parse", "@{upstream}"], timeout=10)
        if current.ok and incoming.ok and current.stdout.strip() != incoming.stdout.strip():
            found.append(entry.name)
    return found


def check_themes(runner: Runner = run) -> list[str]:
    roots = [
        home() / ".config" / "omarchy" / "themes",
        home() / ".local" / "share" / "omarchy" / "themes",
    ]
    found = []
    for root in roots:
        if not root.is_dir():
            continue
        for entry in sorted(root.iterdir()):
            if not entry.is_dir() or not (entry / ".git").exists():
                continue
            fetch = runner(["git", "-C", str(entry), "fetch", "--quiet", "origin"], timeout=30)
            if not fetch.ok:
                continue
            current = runner(["git", "-C", str(entry), "rev-parse", "HEAD"], timeout=10)
            incoming = runner(["git", "-C", str(entry), "rev-parse", "@{upstream}"], timeout=10)
            if current.ok and incoming.ok and current.stdout.strip() != incoming.stdout.strip():
                found.append(entry.name)
    return found


def check_orphans(runner: Runner = run) -> list[str]:
    if os.environ.get("OSU_ORPHAN_CHECK"):
        argv = [os.environ["OSU_ORPHAN_CHECK"]]
    elif which("pacman"):
        argv = ["pacman", "-Qdtq"]
    else:
        return []
    result = runner(argv, timeout=30)
    if result.returncode not in {0, 1}:
        return []
    return _lines(result.stdout)


def arch_news(last_update: datetime | None, acknowledged: set[str]) -> dict[str, Any]:
    if os.environ.get("OSU_SKIP_NEWS") == "1":
        return {"arch_news_items": [], "arch_news_blocking": False, "arch_news_offline": False, "arch_news_warning": ""}
    return news.gate(last_update=last_update, acknowledged=acknowledged)


def collect(
    cfg: dict[str, Any],
    runner: Runner = run,
    *,
    last_update: datetime | None = None,
    acknowledged_news: set[str] | None = None,
) -> dict[str, Any]:
    from osu import progress

    cats = cfg["categories"]
    report: dict[str, Any] = {
        "system": [],
        "aur": [],
        "mise": [],
        "flatpak": [],
        "snap": [],
        "firmware": [],
        "plugins": [],
        "themes": [],
        "cleanup": [],
        "errors": [],
        "news": [],
    }
    for step in (
        "System packages",
        "AUR packages",
        "Dev tools",
        "Flatpak",
        "Snap",
        "Firmware",
        "Plugins",
        "Themes",
        "Orphan packages",
        "Arch news",
    ):
        progress.note_check_step(step, done=False)
    packages, error = check_system(runner)
    if error:
        report["errors"].append(error)
    report["system"] = packages
    progress.note_check_step("System packages", done=not error, failed=bool(error))
    progress.note_check_step("AUR packages", done=False)
    if cats.get("aur"):
        report["aur"] = check_aur(runner)
    else:
        pending_aur = check_aur(runner)
        report["aur_held"] = pending_aur
    progress.note_check_step("AUR packages", done=True)
    progress.note_check_step("Dev tools", done=False)
    if cats.get("mise"):
        report["mise"] = check_mise(runner)
    else:
        report["mise_held"] = check_mise(runner)
    progress.note_check_step("Dev tools", done=True)
    progress.note_check_step("Flatpak", done=False)
    if which("flatpak") or os.environ.get("OSU_FLATPAK_CHECK"):
        pending = check_flatpak(runner)
        if cats.get("flatpak"):
            report["flatpak"] = pending
        else:
            report["flatpak_held"] = pending
    progress.note_check_step("Flatpak", done=True)
    progress.note_check_step("Snap", done=False)
    if which("snap") or os.environ.get("OSU_SNAP_CHECK"):
        pending = check_snap(runner)
        if cats.get("snap"):
            report["snap"] = pending
        else:
            report["snap_held"] = pending
    progress.note_check_step("Snap", done=True)
    progress.note_check_step("Firmware", done=False)
    firmware = check_firmware(runner)
    if cats.get("firmware"):
        report["firmware"] = firmware
    else:
        report["firmware_held"] = firmware
    progress.note_check_step("Firmware", done=True)
    progress.note_check_step("Plugins", done=False)
    plugins = check_plugins(runner)
    if cats.get("plugins"):
        report["plugins"] = plugins
    else:
        report["plugins_held"] = plugins
    progress.note_check_step("Plugins", done=True)
    progress.note_check_step("Themes", done=False)
    themes = check_themes(runner)
    if cats.get("themes"):
        report["themes"] = themes
    else:
        report["themes_held"] = themes
    progress.note_check_step("Themes", done=True)
    progress.note_check_step("Orphan packages", done=False)
    orphans = check_orphans(runner)
    if cats.get("cleanup"):
        report["cleanup"] = orphans
    else:
        report["cleanup_held"] = orphans
    progress.note_check_step("Orphan packages", done=True)
    progress.note_check_step("Arch news", done=False)
    report["arch_news"] = arch_news(last_update, acknowledged_news or set())
    report["news"] = [item["title"] for item in report["arch_news"]["arch_news_items"][:5]]
    progress.note_check_step("Arch news", done=True)
    return report


def combined_update_blocked(cfg: dict[str, Any], report: dict[str, Any]) -> list[str]:
    reasons = []
    cats = cfg["categories"]
    if not cats["system"] or not cats["omarchy"]:
        reasons.append("system packages and Omarchy update together; turn both on to install")
    if not cats["aur"] and report.get("aur_held"):
        reasons.append("AUR updates are waiting, and AUR updates are turned off")
    if not cats["mise"] and report.get("mise_held"):
        reasons.append("dev tool updates are waiting, and mise updates are turned off")
    if not cats["cleanup"] and report.get("system"):
        # Cleanup is part of omarchy update. Off means "show list only", not block.
        pass
    return reasons


def pending_items(cfg: dict[str, Any], report: dict[str, Any]) -> list[dict[str, Any]]:
    sources = {"system": list(report.get("system") or [])}
    if cfg["categories"].get("aur"):
        sources["aur"] = list(report.get("aur") or [])
    return risk.pending_items(sources)


def pending_install_packages(report: dict[str, Any]) -> list[str]:
    return list(report.get("system") or [])


def pending_count(cfg: dict[str, Any], report: dict[str, Any]) -> int:
    """Count every enabled category, not just repo packages."""
    total = len(report.get("system") or [])
    cats = cfg["categories"]
    for key in ("aur", "mise", "flatpak", "snap", "plugins", "themes"):
        if cats.get(key):
            total += len(report.get(key) or [])
    return total


def firmware_notices(report: dict[str, Any]) -> list[str]:
    """Firmware is never installed by this app, even when the category is on."""
    found = list(report.get("firmware") or []) + list(report.get("firmware_held") or [])
    return found
