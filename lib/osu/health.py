"""Read-only health checks. Never stops or restarts a service."""

from __future__ import annotations

import os
import platform
import socket
import time
from pathlib import Path
from typing import Any, Callable
from urllib.error import URLError
from urllib.request import HTTPRedirectHandler, Request, build_opener

from osu.news import safe_text
from osu.risk import needs_reboot
from osu.runner import Result, run, which
from osu.validate import valid_http_url, valid_name, valid_port

Runner = Callable[..., Result]


def check_network(runner: Runner = run) -> tuple[bool, str]:
    try:
        socket.getaddrinfo("archlinux.org", 443)
        return True, "network lookup works"
    except OSError:
        pass
    if which("ping"):
        result = runner(["ping", "-c", "1", "-W", "3", "1.1.1.1"], timeout=6)
        if result.ok:
            return True, "network ping works"
    return False, "the computer could not look up an internet address"


def check_display(runner: Runner = run) -> tuple[bool, str]:
    if which("hyprctl"):
        result = runner(["hyprctl", "monitors"], timeout=5)
        if result.ok and result.stdout.strip():
            return True, "display is working"
        return False, "Hyprland did not report a display"
    display = os.environ.get("WAYLAND_DISPLAY") or os.environ.get("DISPLAY")
    if display:
        return True, "a display session is present"
    return False, "no display session was found"


def check_shell(runner: Runner = run) -> tuple[bool, str]:
    if which("omarchy-shell"):
        result = runner(["omarchy-shell", "shell", "status"], timeout=5)
        if result.ok:
            return True, "Omarchy shell is running"
    result = runner(["pgrep", "-x", "quickshell"], timeout=5)
    if result.returncode == 0:
        return True, "Omarchy shell is running"
    result = runner(["pgrep", "-f", "omarchy-shell"], timeout=5)
    if result.returncode == 0:
        return True, "Omarchy shell is running"
    return False, "Omarchy shell is not running"


def check_service(name: str, user: bool, runner: Runner = run) -> tuple[bool, str]:
    if not valid_name(name):
        return False, "invalid service name"
    argv = ["systemctl", "--user", "is-active", name] if user else ["systemctl", "is-active", name]
    result = runner(argv, timeout=8)
    if result.stdout.strip() == "active":
        return True, f"{name} is running"
    return False, f"{name} is not running"


def check_port(host: str, port: int) -> tuple[bool, str]:
    if host not in {"127.0.0.1", "::1", "localhost"} or not valid_port(port):
        return False, "invalid port check"
    family = socket.AF_INET6 if host == "::1" else socket.AF_INET
    sock = socket.socket(family, socket.SOCK_STREAM)
    sock.settimeout(3)
    try:
        sock.connect((host if host != "localhost" else "127.0.0.1", port))
        return True, f"port {port} is open"
    except OSError:
        return False, f"port {port} is closed"
    finally:
        sock.close()


class UnsafeRedirect(URLError):
    pass


class _CheckedRedirect(HTTPRedirectHandler):
    """Validate every redirect target before following it."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):  # type: ignore[no-untyped-def]
        if not valid_http_url(newurl):
            raise UnsafeRedirect(f"refused redirect to an invalid URL ({code})")
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def check_url(url: str) -> tuple[bool, str]:
    if not valid_http_url(url):
        return False, "invalid URL"
    request = Request(url, method="GET", headers={"User-Agent": "omarchy-safe-update/0.1"})
    opener = build_opener(_CheckedRedirect())
    try:
        with opener.open(request, timeout=8) as response:
            code = getattr(response, "status", 200)
            if 200 <= int(code) < 400:
                return True, f"{url} responded"
            return False, f"{url} returned HTTP {code}"
    except (URLError, TimeoutError, OSError, ValueError) as exc:
        return False, f"{url} did not respond ({safe_text(exc, 200)})"


MAX_PACNEW = 200


class UnitQueryError(Exception):
    pass


def failed_units(runner: Runner = run) -> list[str]:
    """Failed system and user units, as `user:name` for user units.

    Raises UnitQueryError when systemctl cannot answer, so a broken query is
    never mistaken for a healthy system.
    """
    found: list[str] = []
    for prefix, argv in (
        ("", ["systemctl", "--failed", "--no-legend", "--plain"]),
        ("user:", ["systemctl", "--user", "--failed", "--no-legend", "--plain"]),
    ):
        try:
            result = runner(argv, timeout=8)
        except OSError as exc:
            raise UnitQueryError(f"{' '.join(argv[:-3])} could not run ({exc})") from exc
        if not result.ok:
            raise UnitQueryError(f"{' '.join(argv[:-3])} exited with status {result.returncode}")
        for line in result.stdout.splitlines():
            parts = line.replace("●", " ").replace("*", " ").split()
            if parts and valid_name(parts[0]):
                found.append(prefix + parts[0])
    return found


def check_failed_units(before: list[str] | None, runner: Runner = run) -> tuple[bool, str, list[str]]:
    try:
        units = failed_units(runner)
    except UnitQueryError as exc:
        return False, f"failed units could not be checked: {exc}", []
    new = [unit for unit in units if before is None or unit not in before]
    if not units:
        return True, "no failed systemd units", units
    if not new:
        return True, f"{len(units)} unit(s) were already failed before the update: {', '.join(units[:5])}", units
    return False, f"{len(new)} unit(s) failed: {', '.join(new[:5])}", units


def check_audio(runner: Runner = run) -> tuple[bool, str]:
    for unit in ("pipewire", "wireplumber"):
        result = runner(["systemctl", "--user", "is-active", unit], timeout=8)
        if result.stdout.strip() != "active":
            break
    else:
        return True, "PipeWire and WirePlumber are running"
    if which("wpctl"):
        result = runner(["wpctl", "status"], timeout=8)
        if result.ok:
            return True, "wpctl reports the audio server is up"
    if which("pactl"):
        result = runner(["pactl", "info"], timeout=8)
        if result.ok:
            return True, "pactl reports the audio server is up"
    return False, "the audio server (PipeWire) is not running"


# Fixed scan roots. Tests patch these module values; production never takes
# them from the environment.
ETC_DIR = Path("/etc")
MODULES_DIR = Path("/usr/lib/modules")


def etc_dir() -> Path:
    return ETC_DIR


def pacnew_files(root: Path | None = None) -> list[str]:
    """Read-only scan for .pacnew and .pacsave files. Unreadable folders are skipped."""
    found: list[str] = []
    for folder, dirs, files in os.walk(root or etc_dir(), onerror=lambda _exc: None, followlinks=False):
        dirs.sort()
        for name in sorted(files):
            if name.endswith((".pacnew", ".pacsave")):
                found.append(os.path.join(folder, name))
                if len(found) >= MAX_PACNEW:
                    return found
    return found


def modules_dir() -> Path:
    return MODULES_DIR


# pacman is run only as `pacman -Qo`, a read-only ownership query. Tests patch these.
PACMAN = "/usr/bin/pacman"
PROC_DIR = Path("/proc")


def kernel_package_owns(path: Path, runner: Runner = run) -> bool:
    result = runner([PACMAN, "-Qo", "--", str(path)], timeout=15)
    return result.ok


def reboot_required_flag() -> Path:
    return Path.home() / ".local" / "state" / "omarchy" / "reboot-required"


def hyprland_replaced(proc: Path | None = None) -> bool:
    """True when a running Hyprland's executable was replaced on disk."""
    root = proc or PROC_DIR
    try:
        pids = [name for name in os.listdir(root) if name.isdigit()]
    except OSError:
        return False
    for pid in pids:
        try:
            comm = (root / pid / "comm").read_text(encoding="utf-8", errors="replace").strip()
            if comm != "Hyprland":
                continue
            exe = os.readlink(root / pid / "exe")
        except OSError:
            continue
        if "(deleted)" in exe:
            return True
    return False


def reboot_needed(updated: list[str], kernel: str | None = None, runner: Runner = run) -> tuple[bool, str]:
    """The same three signals omarchy-update-restart uses, then this app's package list.

    Every kernel package owns modules.builtin for its version, so a running
    kernel whose modules.builtin is gone or unowned was upgraded or removed.
    """
    running = kernel or platform.release()
    builtin = modules_dir() / running / "modules.builtin"
    if not builtin.is_file() or not kernel_package_owns(builtin, runner):
        return True, f"the running kernel {running} was updated or removed"
    if reboot_required_flag().is_file():
        return True, "Omarchy marked a reboot as required"
    if hyprland_replaced():
        return True, "Hyprland was updated while it was running"
    if needs_reboot(updated):
        return True, "the kernel, firmware, or core libraries changed"
    return False, "no restart needed"


def post_update_report(
    results: list[dict[str, Any]],
    *,
    updated: list[str],
    pacnew_before: list[str],
    runner: Runner = run,
) -> dict[str, Any]:
    reboot, reboot_detail = reboot_needed(updated, runner=runner)
    found = pacnew_files()
    failed = next((item["units"] for item in results if item["name"] == "failed_units"), [])
    return {
        "health_results": results,
        "failed_units": failed,
        "reboot_needed": reboot,
        "reboot_detail": reboot_detail,
        "pacnew_files": found,
        "new_pacnew_files": [path for path in found if path not in pacnew_before],
    }


def snapshot_baseline(cfg: dict[str, Any], runner: Runner = run) -> dict[str, Any]:
    baseline: dict[str, Any] = {"pacnew_files": pacnew_files()}
    if cfg["health"].get("failed_units"):
        try:
            baseline["failed_units"] = failed_units(runner)
        except UnitQueryError:
            # No usable baseline: every failed unit after the update counts as new.
            baseline["failed_units"] = None
    if cfg["health"].get("audio"):
        baseline["audio"], _ = check_audio(runner)
    for item in cfg["health"]["checks"]:
        key = f"{item['type']}:{item.get('name')}"
        if item["type"] == "service":
            ok, _ = check_service(item["name"], item.get("user", True), runner)
        elif item["type"] == "port":
            ok, _ = check_port(item["host"], item["port"])
        else:
            ok, _ = check_url(item["url"])
        baseline[key] = ok
    return baseline


def run_checks(
    cfg: dict[str, Any],
    *,
    baseline: dict[str, Any] | None = None,
    runner: Runner = run,
    sleeper: Callable[[float], None] = time.sleep,
) -> list[dict[str, Any]]:
    deadline = time.time() + int(cfg["health"].get("retry_seconds") or 0)
    last: list[dict[str, Any]] = []
    while True:
        last = _once(cfg, baseline=baseline, runner=runner)
        if all(item["ok"] or item.get("skipped") for item in last):
            return last
        if time.time() >= deadline:
            return last
        sleeper(5)


def _once(
    cfg: dict[str, Any],
    *,
    baseline: dict[str, Any] | None,
    runner: Runner,
) -> list[dict[str, Any]]:
    results: list[dict[str, Any]] = []
    health = cfg["health"]
    if health.get("network"):
        ok, detail = check_network(runner)
        results.append({"name": "network", "ok": ok, "detail": detail})
    if health.get("display"):
        ok, detail = check_display(runner)
        results.append({"name": "display", "ok": ok, "detail": detail})
    if health.get("shell"):
        ok, detail = check_shell(runner)
        results.append({"name": "shell", "ok": ok, "detail": detail})
    if health.get("audio"):
        ok, detail = check_audio(runner)
        skipped = not ok and baseline is not None and baseline.get("audio") is False
        if skipped:
            detail = f"{detail}; it was already down before the update"
        results.append({"name": "audio", "ok": ok or skipped, "detail": detail, "skipped": skipped})
    if health.get("failed_units"):
        before = None if baseline is None else baseline.get("failed_units")
        ok, detail, units = check_failed_units(before, runner)
        results.append({"name": "failed_units", "ok": ok, "detail": detail, "units": units})
    for item in health.get("checks") or []:
        key = f"{item['type']}:{item.get('name')}"
        if item["type"] == "service":
            ok, detail = check_service(item["name"], item.get("user", True), runner)
        elif item["type"] == "port":
            ok, detail = check_port(item["host"], item["port"])
        else:
            ok, detail = check_url(item["url"])
        skipped = False
        if not item.get("required") and baseline is not None and not baseline.get(key, True) and not ok:
            skipped = True
            detail = f"{detail}; it was already down before the update"
        results.append(
            {
                "name": item.get("name") or key,
                "ok": ok or skipped,
                "detail": detail,
                "skipped": skipped,
            }
        )
    return results
