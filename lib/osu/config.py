"""Load and validate the TOML config. Unknown keys are ignored with a warning."""

from __future__ import annotations

import copy
import tomllib
from pathlib import Path
from typing import Any

from osu.news import UNSAFE_RE
from osu.paths import config_file
from osu.validate import valid_http_url, valid_name, valid_port, valid_process

DEFAULTS: dict[str, Any] = {
    "mode": "notify",
    "schedule": {
        "check": "daily",
        "on_calendar": "*-*-* 09:00:00",
        "randomized_delay": "15m",
        "retry_minutes": 15,
        "install_window": "anytime",
        "install_days": ["sun"],
        "install_hour": 14,
    },
    "pause": {
        "until": "",
    },
    "categories": {
        "system": True,
        "omarchy": True,
        "aur": True,
        "plugins": False,
        "themes": False,
        "firmware": False,
        "mise": True,
        "flatpak": True,
        "snap": True,
        "extra_apps": False,
        "cleanup": False,
        "self": False,
    },
    "wait": {
        "enabled": True,
        "on_battery": True,
        "min_battery_percent": 0,
        "metered": True,
        "fullscreen": True,
        "idle_minutes": 0,
        "processes": [],
        "recheck_minutes": 10,
    },
    "quiet_hours": {
        "enabled": True,
        "start": "22:00",
        "end": "08:00",
    },
    "backup": {
        "keep": 5,
        "require_snapshot": True,
    },
    "health": {
        "network": True,
        "display": True,
        "shell": True,
        "audio": True,
        "failed_units": True,
        "retry_seconds": 120,
        "checks": [],
    },
    "notifications": {
        "desktop": True,
    },
    "accessibility": {
        "color_palette": "theme",
        "status_text_labels": False,
        "high_contrast": False,
        "distinct_shapes": False,
        "large_text": False,
        "plain_notifications": False,
        "reduced_motion": False,
    },
    "disk": {
        "min_free_gb": 10,
    },
    "approval": {
        "expires_hours": 24,
    },
    "later": {
        "phone_approval": False,
        "multi_machine": False,
    },
}

ALLOWED_MODES = {"notify", "download", "approve"}
ON_CALENDAR_RE = __import__("re").compile(r"^[A-Za-z0-9*: ,./_-]{3,80}$")
RANDOMIZED_DELAY_RE = __import__("re").compile(r"[0-9]+[smhd]?")
CATEGORY_KEYS = tuple(DEFAULTS["categories"].keys())


class ConfigError(ValueError):
    pass


def _deep_merge(base: dict[str, Any], overlay: dict[str, Any]) -> dict[str, Any]:
    merged = copy.deepcopy(base)
    for key, value in overlay.items():
        if isinstance(value, dict) and isinstance(merged.get(key), dict):
            merged[key] = _deep_merge(merged[key], value)
        else:
            merged[key] = copy.deepcopy(value)
    return merged


def _as_bool(value: Any, name: str) -> bool:
    if isinstance(value, bool):
        return value
    raise ConfigError(f"{name} must be true or false")


def _as_int(value: Any, name: str, minimum: int, maximum: int) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise ConfigError(f"{name} must be an integer")
    if value < minimum or value > maximum:
        raise ConfigError(f"{name} must be between {minimum} and {maximum}")
    return value


MAX_CHECK_NAME = 128


def _check_label(value: Any, index: int) -> str:
    """A health check's display name: printed to terminals and the bar, so plain text only."""
    if not isinstance(value, str):
        raise ConfigError(f"health.checks[{index}] name must be text")
    if len(value) > MAX_CHECK_NAME:
        raise ConfigError(f"health.checks[{index}] name is longer than {MAX_CHECK_NAME} characters")
    if UNSAFE_RE.search(value):
        raise ConfigError(f"health.checks[{index}] name contains control or bidi characters")
    return value.strip()


def _parse_hhmm(value: str, name: str) -> str:
    if not isinstance(value, str) or len(value) != 5 or value[2] != ":":
        raise ConfigError(f"{name} must look like HH:MM")
    hour, minute = value.split(":")
    if not (hour.isdigit() and minute.isdigit()):
        raise ConfigError(f"{name} must look like HH:MM")
    if not (0 <= int(hour) <= 23 and 0 <= int(minute) <= 59):
        raise ConfigError(f"{name} is not a valid time")
    return value


def validate(cfg: dict[str, Any]) -> dict[str, Any]:
    mode = cfg.get("mode", "approve")
    if mode == "automatic":
        raise ConfigError(
            "fully automatic installs are locked off in this version; use mode = \"approve\""
        )
    if mode not in ALLOWED_MODES:
        raise ConfigError("mode must be notify, download, or approve")

    cats = cfg["categories"]
    for key in CATEGORY_KEYS:
        cats[key] = _as_bool(cats.get(key, DEFAULTS["categories"][key]), f"categories.{key}")

    wait = cfg["wait"]
    wait["enabled"] = _as_bool(wait.get("enabled", True), "wait.enabled")
    wait["on_battery"] = _as_bool(wait.get("on_battery", True), "wait.on_battery")
    wait["metered"] = _as_bool(wait.get("metered", True), "wait.metered")
    wait["fullscreen"] = _as_bool(wait.get("fullscreen", True), "wait.fullscreen")
    wait["min_battery_percent"] = _as_int(
        wait.get("min_battery_percent", 0), "wait.min_battery_percent", 0, 100
    )
    wait["idle_minutes"] = _as_int(wait.get("idle_minutes", 0), "wait.idle_minutes", 0, 24 * 60)
    wait["recheck_minutes"] = _as_int(
        wait.get("recheck_minutes", 10), "wait.recheck_minutes", 1, 180
    )
    processes = wait.get("processes") or []
    if not isinstance(processes, list):
        raise ConfigError("wait.processes must be a list of process names")
    cleaned = []
    for item in processes:
        if not isinstance(item, str) or not valid_process(item):
            raise ConfigError(f"invalid process name: {item!r}")
        cleaned.append(item)
    wait["processes"] = cleaned

    quiet = cfg["quiet_hours"]
    quiet["enabled"] = _as_bool(quiet.get("enabled", True), "quiet_hours.enabled")
    quiet["start"] = _parse_hhmm(quiet.get("start", "22:00"), "quiet_hours.start")
    quiet["end"] = _parse_hhmm(quiet.get("end", "08:00"), "quiet_hours.end")

    backup = cfg["backup"]
    backup["keep"] = _as_int(backup.get("keep", 5), "backup.keep", 1, 30)
    backup["require_snapshot"] = _as_bool(
        backup.get("require_snapshot", True), "backup.require_snapshot"
    )

    health = cfg["health"]
    health["network"] = _as_bool(health.get("network", True), "health.network")
    health["display"] = _as_bool(health.get("display", True), "health.display")
    health["shell"] = _as_bool(health.get("shell", True), "health.shell")
    health["audio"] = _as_bool(health.get("audio", True), "health.audio")
    health["failed_units"] = _as_bool(health.get("failed_units", True), "health.failed_units")
    health["retry_seconds"] = _as_int(
        health.get("retry_seconds", 120), "health.retry_seconds", 0, 600
    )
    checks = health.get("checks") or []
    if not isinstance(checks, list):
        raise ConfigError("health.checks must be a list")
    parsed_checks = []
    for index, item in enumerate(checks):
        if not isinstance(item, dict):
            raise ConfigError(f"health.checks[{index}] must be a table")
        kind = item.get("type")
        name = _check_label(item.get("name", ""), index)
        required = bool(item.get("required", False))
        if kind == "service":
            if not isinstance(name, str) or not valid_name(name):
                raise ConfigError(f"health.checks[{index}] has an invalid service name")
            parsed_checks.append(
                {
                    "type": "service",
                    "name": name,
                    "user": bool(item.get("user", True)),
                    "required": required,
                }
            )
        elif kind == "port":
            port = item.get("port")
            host = item.get("host", "127.0.0.1")
            if host not in {"127.0.0.1", "::1", "localhost"}:
                raise ConfigError("health port checks may only target this computer")
            if not isinstance(port, int) or not valid_port(port):
                raise ConfigError(f"health.checks[{index}] has an invalid port")
            parsed_checks.append(
                {
                    "type": "port",
                    "host": host,
                    "port": port,
                    "name": name or f"{host}:{port}",
                    "required": required,
                }
            )
        elif kind == "url":
            url = item.get("url", "")
            if not isinstance(url, str) or not valid_http_url(url):
                raise ConfigError(f"health.checks[{index}] has an invalid URL")
            parsed_checks.append(
                {
                    "type": "url",
                    "url": url,
                    "name": name or url,
                    "required": required,
                }
            )
        else:
            raise ConfigError(
                f"health.checks[{index}] type must be service, port, or url"
            )
    health["checks"] = parsed_checks

    cfg["notifications"]["desktop"] = _as_bool(
        cfg["notifications"].get("desktop", True), "notifications.desktop"
    )
    access = cfg["accessibility"]
    palette = access.get("color_palette", "theme")
    if palette not in {"theme", "colorblind-safe"}:
        raise ConfigError('accessibility.color_palette must be "theme" or "colorblind-safe"')
    access["color_palette"] = palette
    for key in (
        "status_text_labels",
        "high_contrast",
        "distinct_shapes",
        "large_text",
        "plain_notifications",
        "reduced_motion",
    ):
        access[key] = _as_bool(access.get(key, DEFAULTS["accessibility"][key]), f"accessibility.{key}")
    cfg["disk"]["min_free_gb"] = _as_int(
        cfg["disk"].get("min_free_gb", 10), "disk.min_free_gb", 1, 500
    )
    cfg["approval"]["expires_hours"] = _as_int(
        cfg["approval"].get("expires_hours", 24), "approval.expires_hours", 1, 168
    )
    cfg["later"]["phone_approval"] = False
    cfg["later"]["multi_machine"] = False
    schedule = cfg["schedule"]
    calendar = schedule.get("on_calendar", DEFAULTS["schedule"]["on_calendar"])
    if not isinstance(calendar, str) or not ON_CALENDAR_RE.fullmatch(calendar):
        raise ConfigError("schedule.on_calendar is not a valid systemd calendar expression")
    schedule["on_calendar"] = calendar
    delay = schedule.get("randomized_delay", "15m")
    if not isinstance(delay, str) or len(delay) > 16 or not RANDOMIZED_DELAY_RE.fullmatch(delay):
        raise ConfigError("schedule.randomized_delay must be a short systemd time span")
    schedule["randomized_delay"] = delay
    schedule["retry_minutes"] = _as_int(
        schedule.get("retry_minutes", 15), "schedule.retry_minutes", 5, 180
    )
    return cfg


def load(path: Path | None = None) -> dict[str, Any]:
    cfg_path = path or config_file()
    data: dict[str, Any] = {}
    if cfg_path.is_file():
        if cfg_path.is_symlink():
            raise ConfigError(f"refusing to read config through a symlink: {cfg_path}")
        with cfg_path.open("rb") as handle:
            loaded = tomllib.load(handle)
        if not isinstance(loaded, dict):
            raise ConfigError("config file must be a TOML table")
        data = loaded
    merged = _deep_merge(DEFAULTS, data)
    # Planned hook only. v1 ignores any leftover [omakeel] table.
    merged.pop("omakeel", None)
    return validate(merged)


def _toml_value(value: Any) -> str:
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, int) and not isinstance(value, bool):
        return str(value)
    if isinstance(value, list):
        return "[" + ", ".join(_toml_value(item) for item in value) + "]"
    text = str(value).replace("\\", "\\\\").replace('"', '\\"')
    return f'"{text}"'


def dumps(cfg: dict[str, Any]) -> str:
    """Write the known settings. Comments from a hand-edited file are not kept."""
    lines = [
        "# Written by omarchy-safe-update.",
        f"mode = {_toml_value(cfg['mode'])}",
        "",
    ]
    for section in (
        "schedule",
        "categories",
        "wait",
        "quiet_hours",
        "backup",
        "health",
        "notifications",
        "accessibility",
        "disk",
        "approval",
    ):
        lines.append(f"[{section}]")
        table = cfg[section]
        for key, value in table.items():
            if key == "checks":
                continue
            lines.append(f"{key} = {_toml_value(value)}")
        lines.append("")
    for check in cfg.get("health", {}).get("checks") or []:
        lines.append("[[health.checks]]")
        for key, value in check.items():
            lines.append(f"{key} = {_toml_value(value)}")
        lines.append("")
    return "\n".join(lines)


def save(cfg: dict[str, Any], path: Path | None = None) -> dict[str, Any]:
    from osu.atomic import write_text

    validated = validate(copy.deepcopy(cfg))
    dest = path or config_file()
    if dest.is_symlink():
        raise ConfigError(f"refusing to write config through a symlink: {dest}")
    write_text(dest, dumps(validated), mode=0o600)
    return validated


def _assign(cfg: dict[str, Any], key: str, value: str) -> bool:
    """Apply one setting in memory. Return True when the schedule changed."""
    parts = key.split(".")
    if len(parts) == 1:
        if parts[0] != "mode":
            raise ConfigError("only mode can be set without a section")
        if value not in ALLOWED_MODES:
            raise ConfigError("mode must be notify, download, or approve")
        changed = cfg.get("mode") != value
        cfg["mode"] = value
        return False
    if len(parts) != 2:
        raise ConfigError(f"unknown setting: {key}")
    section, name = parts
    if section not in cfg or not isinstance(cfg[section], dict) or name not in cfg[section]:
        raise ConfigError(f"unknown setting: {key}")
    current = cfg[section][name]
    if isinstance(current, bool):
        lowered = value.strip().lower()
        if lowered not in {"true", "false", "1", "0", "yes", "no", "on", "off"}:
            raise ConfigError(f"{key} must be true or false")
        cfg[section][name] = lowered in {"true", "1", "yes", "on"}
    elif isinstance(current, int) and not isinstance(current, bool):
        cfg[section][name] = int(value)
    elif isinstance(current, list):
        raise ConfigError(f"{key} cannot be set from the status window")
    else:
        cfg[section][name] = value
    return key.startswith("schedule.") and cfg[section][name] != current


def save_values(updates: dict[str, str]) -> dict[str, Any]:
    """Validate every change, then write the config once."""
    cfg = load()
    schedule_changed = False
    for key, value in updates.items():
        if _assign(cfg, key, value):
            schedule_changed = True
    previous = config_file().read_text(encoding="utf-8") if config_file().is_file() else None
    saved = save(cfg)
    from osu import timer

    if schedule_changed:
        previous_units = timer.snapshot_units()
        try:
            ok, detail = timer.apply_schedule(saved, enable=timer.timers_allowed())
        except (FileExistsError, TimeoutError) as exc:
            _restore_config_text(previous)
            timer.restore_units(previous_units)
            raise ConfigError(str(exc)) from exc
        if not ok:
            _restore_config_text(previous)
            timer.restore_units(previous_units)
            raise ConfigError(detail or "could not apply the new schedule")
    return saved


def _restore_config_text(previous: str | None) -> None:
    from osu.atomic import write_text

    if previous is None:
        return
    write_text(config_file(), previous, mode=0o600)


def set_value(key: str, value: str) -> dict[str, Any]:
    return save_values({key: value})


def bundled_categories_off(cfg: dict[str, Any]) -> list[str]:
    cats = cfg["categories"]
    names = []
    if not cats["system"] or not cats["omarchy"]:
        names.append("system/omarchy")
    for key in ("aur", "mise", "cleanup"):
        if not cats[key]:
            names.append(key)
    return names
