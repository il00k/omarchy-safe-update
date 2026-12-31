"""Read-only health checks. Never stops or restarts a service."""

from __future__ import annotations

import socket
import time
from typing import Any, Callable
from urllib.error import URLError
from urllib.request import Request, urlopen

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
    display = __import__("os").environ.get("WAYLAND_DISPLAY") or __import__("os").environ.get("DISPLAY")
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


def check_url(url: str) -> tuple[bool, str]:
    if not valid_http_url(url):
        return False, "invalid URL"
    request = Request(url, method="GET", headers={"User-Agent": "omarchy-safe-update/0.1"})
    try:
        with urlopen(request, timeout=8) as response:
            code = getattr(response, "status", 200)
            if 200 <= int(code) < 400:
                return True, f"{url} responded"
            return False, f"{url} returned HTTP {code}"
    except (URLError, TimeoutError, OSError, ValueError) as exc:
        return False, f"{url} did not respond ({exc})"


def snapshot_baseline(cfg: dict[str, Any], runner: Runner = run) -> dict[str, bool]:
    baseline: dict[str, bool] = {}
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
    baseline: dict[str, bool] | None = None,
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
    baseline: dict[str, bool] | None,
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
