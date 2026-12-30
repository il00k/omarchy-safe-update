"""Update flow: check, download, approve, wait, backup, omarchy update, health."""

from __future__ import annotations

import os
import sys
from datetime import timedelta
from typing import Any, Callable

from osu import backup, check, conditions, download, health, notify, omakeel, snapshot
from osu.config import bundled_categories_off
from osu.paths import ensure_private_dir, state_dir
from osu.risk import classify
from osu.runner import Result, run, run_passthrough, which
from osu.state import (
    append_history,
    exclusive_lock,
    iso,
    load_state,
    parse_iso,
    save_state,
    utcnow,
)

Runner = Callable[..., Result]


def _set(state: dict[str, Any], **kwargs: Any) -> dict[str, Any]:
    state.update(kwargs)
    save_state(state)
    return state


def _paused(state: dict[str, Any]) -> bool:
    until = parse_iso(state.get("paused_until") or "")
    if until and until > utcnow():
        return True
    if state.get("phase") == "paused" and not state.get("paused_until"):
        return True
    return False


def tick(cfg: dict[str, Any], *, dry_run: bool = False, runner: Runner = run) -> dict[str, Any]:
    with exclusive_lock():
        state = load_state()
        if _paused(state):
            return _set(
                state,
                phase="paused",
                color="gray",
                label="Paused",
                detail="Updates are paused.",
            )
        if state.get("phase") == "waiting" and state.get("approved_at"):
            return _continue_waiting(cfg, state, dry_run=dry_run, runner=runner)
        return _check_and_download(cfg, state, dry_run=dry_run, runner=runner)


def check_now(cfg: dict[str, Any], *, dry_run: bool = False, runner: Runner = run) -> dict[str, Any]:
    with exclusive_lock():
        state = load_state()
        return _check_and_download(cfg, state, dry_run=dry_run, runner=runner)


def _check_and_download(
    cfg: dict[str, Any],
    state: dict[str, Any],
    *,
    dry_run: bool,
    runner: Runner,
) -> dict[str, Any]:
    _set(state, phase="checking", color="gray", label="Checking", detail="Looking for updates.")
    report = check.collect(cfg, runner)
    packages = check.pending_install_packages(report)
    blocked = check.combined_update_blocked(cfg, report)
    held_notes = []
    if report.get("firmware_held"):
        held_notes.append(f"{len(report['firmware_held'])} firmware update(s) available (notify only)")
    if report.get("plugins_held"):
        held_notes.append("plugin updates are notify only")
    risk, note = classify(packages)
    state["packages"] = packages
    state["categories"] = {
        key: report.get(key) or report.get(f"{key}_held") or []
        for key in ("system", "aur", "mise", "flatpak", "snap", "firmware", "plugins", "cleanup")
    }
    state["news"] = report.get("news") or []
    state["last_check"] = iso()
    state["risk"] = risk
    append_history({"event": "check", "count": len(packages), "dry_run": dry_run})

    if report.get("errors") and not packages:
        notify.send(cfg, "Update check failed", report["errors"][0], event="check_failed", runner=runner)
        return _set(
            state,
            phase="failed",
            color="orange",
            label="Check failed",
            detail=report["errors"][0],
        )

    if not packages and not held_notes:
        return _set(
            state,
            phase="idle",
            color="gray",
            label="No updates",
            detail="This computer is up to date.",
            waiting_for=[],
        )

    download_note = ""
    if packages and cfg.get("mode") in {"download", "approve"}:
        wait_reasons = []
        if cfg["wait"].get("metered") and conditions.metered_network(runner):
            wait_reasons.append("the network is metered")
        if wait_reasons:
            download_note = "Download waiting: " + "; ".join(wait_reasons)
        else:
            ok, download_note = download.download_system(packages, runner=runner, dry_run=dry_run)
            if ok:
                state["last_download"] = iso()
            else:
                notify.send(cfg, "Download failed", download_note, event="check_failed", runner=runner)
                return _set(
                    state,
                    phase="failed",
                    color="orange",
                    label="Download failed",
                    detail=download_note,
                )

    detail_parts = [note]
    if blocked:
        detail_parts.extend(blocked)
    detail_parts.extend(held_notes)
    if download_note:
        detail_parts.append(download_note)
    if state["news"]:
        detail_parts.append("Arch news is available; read it before updating.")
    label = "Updates ready" if packages else "Notices"
    color = "orange" if risk in {"medium", "high"} or blocked or state["news"] else "blue"
    if not packages:
        color = "gray"
        label = "No system updates"
    notify.send(
        cfg,
        label,
        " ".join(detail_parts)[:300],
        event="ready",
        runner=runner,
    )
    return _set(
        state,
        phase="ready" if packages else "idle",
        color=color,
        label=label,
        detail=" ".join(detail_parts),
        waiting_for=[],
        cancel_requested=False,
    )


def approve(
    cfg: dict[str, Any],
    *,
    assume_yes: bool = False,
    dry_run: bool = False,
    runner: Runner = run,
    confirmer: Callable[[str], bool] | None = None,
) -> dict[str, Any]:
    with exclusive_lock():
        state = load_state()
        if _paused(state):
            print("Updates are paused.")
            return state
        if state.get("phase") not in {"ready", "waiting", "failed"}:
            print(state.get("detail") or "Nothing to approve.")
            return state
        print(state.get("label"))
        print(state.get("detail"))
        if state.get("packages"):
            print("Packages:")
            for line in state["packages"][:40]:
                print(f"  {line}")
            extra = len(state["packages"]) - 40
            if extra > 0:
                print(f"  ... and {extra} more")
        if state.get("news"):
            print("Arch news:")
            for title in state["news"]:
                print(f"  {title}")
        prompt = "Approve this update? Type yes to continue: "
        if not assume_yes:
            ask = confirmer or (lambda text: input(text).strip().lower() in {"y", "yes"})
            if not ask(prompt):
                print("Cancelled.")
                return state
        state["approved_at"] = iso()
        state["cancel_requested"] = False
        save_state(state)
    return continue_after_approval(cfg, dry_run=dry_run, runner=runner)


def continue_after_approval(
    cfg: dict[str, Any],
    *,
    dry_run: bool = False,
    runner: Runner = run,
) -> dict[str, Any]:
    with exclusive_lock():
        state = load_state()
        return _continue_waiting(cfg, state, dry_run=dry_run, runner=runner)


def _approval_expired(cfg: dict[str, Any], state: dict[str, Any]) -> bool:
    approved = parse_iso(state.get("approved_at") or "")
    if not approved:
        return True
    hours = int(cfg["approval"]["expires_hours"])
    return utcnow() - approved > timedelta(hours=hours)


def _continue_waiting(
    cfg: dict[str, Any],
    state: dict[str, Any],
    *,
    dry_run: bool,
    runner: Runner,
) -> dict[str, Any]:
    if state.get("cancel_requested"):
        return _set(
            state,
            phase="ready",
            color="blue",
            label="Updates ready",
            detail="The update was cancelled before it started.",
            approved_at="",
            waiting_for=[],
            cancel_requested=False,
        )
    if _approval_expired(cfg, state):
        return _set(
            state,
            phase="ready",
            color="blue",
            label="Updates ready",
            detail="Approval expired. Approve again when you are ready.",
            approved_at="",
        )
    reasons = conditions.evaluate_wait(cfg, runner=runner)
    blocked = check.combined_update_blocked(
        cfg,
        {
            "aur_held": (state.get("categories") or {}).get("aur") if not cfg["categories"]["aur"] else [],
            "mise_held": (state.get("categories") or {}).get("mise") if not cfg["categories"]["mise"] else [],
        },
    )
    reasons.extend(blocked)
    if reasons:
        notify.send(
            cfg,
            "Update waiting",
            "Waiting: " + "; ".join(reasons),
            event="waiting",
            runner=runner,
        )
        return _set(
            state,
            phase="waiting",
            color="orange",
            label="Waiting",
            detail="Waiting: " + "; ".join(reasons),
            waiting_for=reasons,
        )
    return _install(cfg, state, dry_run=dry_run, runner=runner)


def _install(
    cfg: dict[str, Any],
    state: dict[str, Any],
    *,
    dry_run: bool,
    runner: Runner,
) -> dict[str, Any]:
    if cfg["backup"]["require_snapshot"]:
        ok, detail = snapshot.snapshot_support(runner)
        if not ok:
            notify.send(cfg, "Update stopped", detail, event="snapshot_missing", runner=runner)
            return _set(state, phase="failed", color="orange", label="Stopped", detail=detail)

    baseline = health.snapshot_baseline(cfg, runner)
    ensure_private_dir(state_dir())
    try:
        if dry_run:
            backup_id = "dry-run"
        else:
            backup_id, _archive = backup.create_backup()
            backup.prune_backups(int(cfg["backup"]["keep"]))
    except OSError as exc:
        detail = f"Could not back up ~/.config: {exc}"
        notify.send(cfg, "Update stopped", detail, event="backup_failed", runner=runner)
        return _set(state, phase="failed", color="orange", label="Stopped", detail=detail)

    keel = omakeel.pre_update_check(cfg, runner)
    state["omakeel"] = keel
    if keel.get("blocked"):
        notify.send(cfg, "Update stopped", keel["detail"], event="ready", runner=runner)
        return _set(
            state,
            phase="ready",
            color="orange",
            label="Review security",
            detail=keel["detail"] + " Approve again after you have reviewed OmaKeel.",
            approved_at="",
        )

    _set(
        state,
        phase="installing",
        color="orange",
        label="Installing",
        detail="Omarchy's own update is running. Type your password in that window.",
        backup_id=backup_id,
        waiting_for=[],
    )
    append_history({"event": "install_start", "backup_id": backup_id, "dry_run": dry_run})

    update_cmd = os.environ.get("OSU_OMARCHY_UPDATE")
    if update_cmd:
        argv = [update_cmd]
    elif which("omarchy"):
        argv = ["omarchy", "update"]
    else:
        detail = "omarchy update was not found."
        return _set(state, phase="failed", color="orange", label="Failed", detail=detail)

    if dry_run:
        print("dry-run: would run:", " ".join(argv))
        code = 0
    else:
        print("Starting Omarchy's update. Type your password if asked. This updater never stores it.")
        code = run_passthrough(argv)

    if code != 0:
        detail = f"omarchy update exited with status {code}."
        notify.send(cfg, "Update failed", detail, event="install_failed", runner=runner)
        append_history({"event": "install_failed", "code": code})
        return _set(state, phase="failed", color="orange", label="Failed", detail=detail)

    _set(state, phase="health", color="orange", label="Checking health", detail="Running health checks.")
    results = health.run_checks(cfg, baseline=baseline, runner=runner)
    state["health"] = results
    failed = [item for item in results if not item.get("ok")]
    append_history({"event": "health", "failed": [item["name"] for item in failed]})
    if failed:
        detail = "Health checks failed: " + ", ".join(item["name"] for item in failed)
        notify.send(cfg, "Health check failed", detail, event="health_failed", runner=runner)
        print(detail)
        print(snapshot.rollback_instructions())
        return _set(
            state,
            phase="failed",
            color="orange",
            label="Needs attention",
            detail=detail + " Rollback is available.",
            last_result="health_failed",
        )
    notify.send(cfg, "Update finished", "Health checks passed.", event="done", runner=runner)
    return _set(
        state,
        phase="idle",
        color="gray",
        label="No updates",
        detail="The last update finished and health checks passed.",
        packages=[],
        approved_at="",
        last_result="ok",
        waiting_for=[],
    )


def cancel() -> dict[str, Any]:
    with exclusive_lock():
        state = load_state()
        if state.get("phase") == "installing":
            print("Omarchy's update has already started and cannot be cancelled from here.")
            return state
        if state.get("phase") in {"waiting", "ready"}:
            state["cancel_requested"] = True
            state["approved_at"] = ""
            return _set(
                state,
                phase="ready" if state.get("packages") else "idle",
                color="blue" if state.get("packages") else "gray",
                label="Updates ready" if state.get("packages") else "No updates",
                detail="Cancelled. Nothing was installed.",
                waiting_for=[],
                cancel_requested=False,
            )
        print("Nothing to cancel.")
        return state


def pause(until: str = "") -> dict[str, Any]:
    with exclusive_lock():
        state = load_state()
        stamp = ""
        if until in {"1d", "day"}:
            stamp = iso(utcnow() + timedelta(days=1))
        elif until in {"1w", "week"}:
            stamp = iso(utcnow() + timedelta(days=7))
        return _set(
            state,
            phase="paused",
            color="gray",
            label="Paused",
            detail="Updates are paused." + (f" Until {stamp}." if stamp else ""),
            paused_until=stamp,
        )


def resume() -> dict[str, Any]:
    with exclusive_lock():
        state = load_state()
        return _set(
            state,
            phase="idle",
            color="gray",
            label="No updates",
            detail="Updates resumed. The next check will look for new packages.",
            paused_until="",
        )


def open_approval_terminal() -> int:
    launcher = None
    if which("omarchy-launch-terminal"):
        launcher = ["omarchy-launch-terminal", "omarchy-safe-update", "approve"]
    elif which("xdg-terminal-exec"):
        launcher = ["xdg-terminal-exec", "omarchy-safe-update", "approve"]
    if launcher:
        os.execvp(launcher[0], launcher)
    print("Open a terminal and run: omarchy-safe-update approve")
    return 0
