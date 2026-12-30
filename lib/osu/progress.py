"""Record real check, download, and install progress for the status window."""

from __future__ import annotations

import json
import os
import re
from typing import Any

from osu.paths import ensure_private_dir, progress_file, state_dir

STATES = {"queued", "pending", "downloading", "installing", "done", "failed"}

_DOWNLOADING = re.compile(r"^(?P<name>\S+)\s+downloading\.\.\.\s*$")
_PERCENT = re.compile(
    r"^\s*(?P<name>\S+)\s+(?P<size>[\d.]+\s*[KMGT]?i?B)\b.*?(?P<percent>\d+)%\s*$",
    re.IGNORECASE,
)
_STEP = re.compile(
    r"^\((?P<index>\d+)/(?P<total>\d+)\)\s+"
    r"(?P<action>upgrading|installing|reinstalling|downgrading|removing)\s+"
    r"(?P<name>\S+)"
)
_ERROR = re.compile(r"^error:\s*(?P<detail>.+)$", re.IGNORECASE)
_FAILED_FILE = re.compile(r"failed retrieving file '(?P<file>[^']+)'", re.IGNORECASE)
_ANSI = re.compile(r"\x1b\[[0-9;?]*[ -/]*[@-~]")


def idle_progress(*, mode: str = "notify") -> dict[str, Any]:
    not_downloading = mode == "notify"
    return {
        "activity": "not_downloading" if not_downloading else "idle",
        "label": "Not downloading" if not_downloading else "Idle",
        "detail": (
            "Notify only does not download packages."
            if not_downloading
            else "Nothing is running."
        ),
        "progress_known": False,
        "completed": 0,
        "total": 0,
        "items": [],
    }


def load_progress(mode: str | None = None) -> dict[str, Any]:
    path = progress_file()
    if not path.is_file():
        return idle_progress(mode=mode or "notify")
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return idle_progress(mode=mode or "notify")
    if not isinstance(data, dict):
        return idle_progress(mode=mode or "notify")
    if mode and data.get("activity") in {"idle", "not_downloading"}:
        return idle_progress(mode=mode)
    return data


def save_progress(data: dict[str, Any]) -> dict[str, Any]:
    ensure_private_dir(state_dir())
    path = progress_file()
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(json.dumps(data, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    tmp.chmod(0o600)
    os.replace(tmp, path)
    return data


def set_idle(mode: str = "notify") -> dict[str, Any]:
    return save_progress(idle_progress(mode=mode))


def start_activity(activity: str, label: str, names: list[str] | None = None) -> dict[str, Any]:
    items = []
    for name in names or []:
        items.append({"name": _queued_name(name), "size": "", "state": "queued", "percent": None})
    return save_progress(
        {
            "activity": activity,
            "label": label,
            "detail": label,
            "progress_known": bool(items),
            "completed": 0,
            "total": len(items),
            "items": items,
        }
    )


def note_check_step(name: str, *, done: bool, failed: bool = False) -> dict[str, Any]:
    data = load_progress()
    if data.get("activity") != "checking":
        data = start_activity("checking", "Checking", [])
        data["progress_known"] = False
    items = list(data.get("items") or [])
    found = next((item for item in items if item.get("name") == name), None)
    if found is None:
        found = {"name": name, "size": "", "state": "queued", "percent": None}
        items.append(found)
    if failed:
        found["state"] = "failed"
    elif done:
        found["state"] = "done"
    else:
        found["state"] = "pending"
    data["items"] = items
    data["total"] = len(items)
    data["completed"] = sum(1 for item in items if item.get("state") in {"done", "failed"})
    data["progress_known"] = data["total"] > 0
    data["detail"] = name
    return save_progress(data)


def finish_activity(*, ok: bool, detail: str = "") -> dict[str, Any]:
    data = load_progress()
    items = list(data.get("items") or [])
    for item in items:
        if item.get("state") in {"queued", "downloading", "installing"}:
            item["state"] = "done" if ok else "failed"
    data["items"] = items
    data["completed"] = sum(1 for item in items if item.get("state") == "done")
    data["total"] = len(items)
    data["progress_known"] = data["total"] > 0
    if detail:
        data["detail"] = detail
    if not ok:
        data["label"] = "Failed"
    return save_progress(data)


def feed_line(line: str) -> dict[str, Any] | None:
    cleaned = _ANSI.sub("", line).replace("\r", "\n")
    result = None
    for part in cleaned.splitlines():
        parsed = _feed_one(part)
        if parsed is not None:
            result = parsed
    return result


def _feed_one(line: str) -> dict[str, Any] | None:
    text = line.strip()
    if not text:
        return None
    data = load_progress()
    changed = False

    step = _STEP.match(text)
    if step:
        name = step.group("name")
        index = int(step.group("index"))
        total = int(step.group("total"))
        _mark_previous_done(data, name)
        item = _item(data, name)
        item["state"] = "installing"
        data["activity"] = "installing"
        data["label"] = "Installing"
        data["total"] = total
        data["completed"] = max(0, index - 1)
        data["progress_known"] = total > 0
        data["detail"] = f"{step.group('action')} {name}"
        changed = True

    downloading = _DOWNLOADING.match(text)
    if downloading:
        name = _package_name(downloading.group("name"))
        item = _item(data, name)
        if item.get("state") == "queued":
            item["state"] = "downloading"
        data["activity"] = "downloading"
        data["label"] = "Downloading"
        data["detail"] = name
        changed = True

    percent = _PERCENT.match(text)
    if percent:
        name = _package_name(percent.group("name"))
        item = _item(data, name)
        item["size"] = percent.group("size")
        item["percent"] = int(percent.group("percent"))
        if item["percent"] >= 100:
            item["state"] = "done"
        elif item.get("state") in {"queued", ""}:
            item["state"] = "downloading"
        data["activity"] = data.get("activity") if data.get("activity") in {"downloading", "installing"} else "downloading"
        data["label"] = "Downloading" if data["activity"] == "downloading" else data.get("label") or "Downloading"
        data["detail"] = f"{name} {item['percent']}%"
        _recount(data)
        changed = True

    failed_file = _FAILED_FILE.search(text)
    if failed_file:
        name = _package_name(failed_file.group("file"))
        item = _item(data, name)
        item["state"] = "failed"
        data["detail"] = text
        _recount(data)
        changed = True
    elif _ERROR.match(text) and data.get("activity") in {"downloading", "installing", "checking"}:
        data["detail"] = text
        changed = True

    if not changed:
        return None
    return save_progress(data)


def _package_name(raw: str) -> str:
    name = raw.strip()
    for suffix in (".pkg.tar.zst", ".pkg.tar.xz", ".pkg.tar.gz", ".pkg.tar"):
        if name.endswith(suffix):
            name = name[: -len(suffix)]
            break
    return name


def _queued_name(raw: str) -> str:
    text = _package_name(raw)
    return text.split()[0] if text else text


def _matches(queued: str, live: str) -> bool:
    return queued == live or live.startswith(queued + "-") or queued.startswith(live + "-")


def _item(data: dict[str, Any], name: str) -> dict[str, Any]:
    items = list(data.get("items") or [])
    matches = [item for item in items if _matches(str(item.get("name") or ""), name)]
    if matches:
        chosen = max(matches, key=lambda item: len(str(item.get("name") or "")))
        data["items"] = items
        return chosen
    item = {"name": name, "size": "", "state": "queued", "percent": None}
    items.append(item)
    data["items"] = items
    return item


def _mark_previous_done(data: dict[str, Any], current: str) -> None:
    for item in data.get("items") or []:
        if item.get("name") != current and item.get("state") == "installing":
            item["state"] = "done"


def _recount(data: dict[str, Any]) -> None:
    items = list(data.get("items") or [])
    data["total"] = len(items)
    data["completed"] = sum(1 for item in items if item.get("state") in {"done", "failed"})
    data["progress_known"] = data["total"] > 0
