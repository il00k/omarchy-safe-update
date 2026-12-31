"""Update flow: check, optional download, approve, wait, backup, omarchy update, health."""

from __future__ import annotations

import os
from datetime import timedelta
from typing import Any, Callable

from osu import backup, check, conditions, download, health, notify, progress, snapshot, timer
from osu.paths import cancel_flag, ensure_private_dir, state_dir
from osu.risk import classify
from osu.runner import Result, run, run_passthrough, which
from osu.state import (
    append_history,
    exclusive_lock,
    iso,
    load_state,
    parse_iso,
    pause_is_active,
    save_state,
    utcnow,
)

Runner = Callable[..., Result]


def _set(state: dict[str, Any], **kwargs: Any) -> dict[str, Any]:
    state.update(kwargs)
    save_state(state)
    timer.sync_retry_timer(
        bool(state.get("retry_needed"))
        and not _paused(state)
        and timer.timers_allowed()
    )
    return state


def _held_note(count: int, kind: str) -> str:
    if count == 1:
        return f"1 {kind} update is available and stays notify-only."
    return f"{count} {kind} updates are available and stay notify-only."


def _paused(state: dict[str, Any]) -> bool:
    return pause_is_active(state)


def clear_expired_pause(state: dict[str, Any]) -> dict[str, Any]:
    if state.get("phase") == "paused" and not _paused(state):
        state["paused_until"] = ""
        saved = state.pop("paused_from", None)
        if isinstance(saved, dict) and saved.get("phase") in {"ready", "waiting", "failed", "idle"}:
            restored_phase = saved["phase"]
            if restored_phase == "waiting" and saved.get("approved_at"):
                restored_phase = "ready" if int(state.get("pending_count") or 0) > 0 else "idle"
                state["phase"] = restored_phase
                state["label"] = "Updates ready" if restored_phase == "ready" else "No updates"
                state["color"] = "orange" if state.get("risk") in {"medium", "high"} else (
                    "blue" if restored_phase == "ready" else "gray"
                )
                state["detail"] = "The pause ended. Approve again when you want Omarchy to install."
                state["waiting_for"] = []
                state["retry_needed"] = False
            else:
                state["phase"] = restored_phase
                state["label"] = saved.get("label") or state.get("label")
                state["color"] = saved.get("color") or "gray"
                state["detail"] = saved.get("detail") or "The pause ended."
            if saved.get("last_result"):
                state["last_result"] = saved["last_result"]
        elif state.get("retry_needed"):
            state["phase"] = "waiting"
            state["label"] = "Waiting"
            state["color"] = "orange"
            state["detail"] = "The pause ended."
        elif int(state.get("pending_count") or 0) > 0:
            state["phase"] = "ready"
            state["label"] = "Updates ready"
            state["color"] = "orange" if state.get("risk") in {"medium", "high"} else "blue"
            state["detail"] = "The pause ended."
        else:
            state["phase"] = "idle"
            state["label"] = "Not checked yet" if not state.get("checked") else "No updates"
            state["color"] = "gray"
            state["detail"] = "The pause ended."
        save_state(state)
        timer.sync_retry_timer(bool(state.get("retry_needed")) and state.get("timers_enabled", True))
    return state


def tick(
    cfg: dict[str, Any],
    *,
    dry_run: bool = False,
    scheduled: bool = False,
    retry: bool = False,
    runner: Runner = run,
) -> dict[str, Any]:
    with exclusive_lock():
        state = clear_expired_pause(load_state())
        if _paused(state):
            return _set(
                state,
                phase="paused",
                color="gray",
                label="Paused",
                detail="Updates are paused.",
            )
        if retry and not state.get("retry_needed") and state.get("phase") != "waiting":
            timer.sync_retry_timer(False)
            return state
        if state.get("phase") == "waiting" and state.get("approved_at"):
            return _continue_waiting(cfg, state, dry_run=dry_run, runner=runner)
        if scheduled or retry:
            blocked = _guard_reasons(cfg, runner)
            if blocked:
                notify.send(
                    cfg,
                    "Update check waiting",
                    "Waiting: " + "; ".join(blocked),
                    event="waiting",
                    runner=runner,
                )
                return _set(
                    state,
                    phase="waiting" if state.get("checked") else "idle",
                    color="orange",
                    label="Waiting",
                    detail="Waiting: " + "; ".join(blocked),
                    waiting_for=blocked,
                    retry_needed=True,
                )
        return _check_and_download(cfg, state, dry_run=dry_run, runner=runner)


def check_now(cfg: dict[str, Any], *, dry_run: bool = False, runner: Runner = run) -> dict[str, Any]:
    with exclusive_lock():
        state = clear_expired_pause(load_state())
        if _paused(state):
            return _set(
                state,
                phase="paused",
                color="gray",
                label="Paused",
                detail="Updates are paused.",
            )
        state["approved_at"] = ""
        return _check_and_download(cfg, state, dry_run=dry_run, runner=runner)


def _guard_reasons(cfg: dict[str, Any], runner: Runner) -> list[str]:
    reasons = conditions.evaluate_wait(
        cfg,
        runner=runner,
        disk_path=os.environ.get("OSU_DISK_PATH", "/"),
    )
    return reasons


def _check_and_download(
    cfg: dict[str, Any],
    state: dict[str, Any],
    *,
    dry_run: bool,
    runner: Runner,
) -> dict[str, Any]:
    _set(state, phase="checking", color="gray", label="Checking…", detail="Looking for updates.")
    progress.start_activity("checking", "Checking…")
    report = check.collect(cfg, runner)
    packages = check.pending_install_packages(report)
    count = check.pending_count(cfg, report)
    blocked = check.combined_update_blocked(cfg, report)
    held_notes = []
    firmware = check.firmware_notices(report)
    if firmware:
        held_notes.append(
            f"{len(firmware)} firmware update(s) available. Run: omarchy update firmware"
        )
    if report.get("plugins_held"):
        held_notes.append(_held_note(len(report["plugins_held"]), "plugin"))
    if report.get("themes_held"):
        held_notes.append(_held_note(len(report["themes_held"]), "theme"))
    seen_news = set(state.get("seen_news") or [])
    new_news = [title for title in (report.get("news") or []) if title not in seen_news]
    extra_bits = []
    if cfg["categories"].get("aur") and report.get("aur"):
        extra_bits.append(f"{len(report['aur'])} AUR")
    if cfg["categories"].get("mise") and report.get("mise"):
        extra_bits.append(f"{len(report['mise'])} dev tool")
    risk, note = classify(packages)
    state["packages"] = packages
    state["pending_count"] = count
    state.pop("category_error", None)
    state["categories"] = {
        key: report.get(key) or report.get(f"{key}_held") or []
        for key in ("system", "aur", "mise", "flatpak", "snap", "firmware", "plugins", "themes", "cleanup")
    }
    state["news"] = new_news
    state["seen_news"] = list(seen_news.union(report.get("news") or []))
    state["last_check"] = iso()
    state["checked"] = True
    state["risk"] = risk
    append_history({"event": "check", "count": count, "dry_run": dry_run})
    progress.finish_activity(ok=not report.get("errors"), detail="Check finished.")

    if report.get("errors") and count == 0:
        notify.send(cfg, "Update check failed", report["errors"][0], event="check_failed", runner=runner)
        progress.set_idle(str(cfg.get("mode") or "notify"))
        return _set(
            state,
            phase="failed",
            color="orange",
            label="Check failed",
            detail=report["errors"][0],
            retry_needed=True,
        )

    if count == 0 and not held_notes:
        progress.set_idle(str(cfg.get("mode") or "notify"))
        return _set(
            state,
            phase="idle",
            color="gray",
            label="No updates",
            detail="This computer is up to date.",
            waiting_for=[],
            retry_needed=False,
        )

    download_note = ""
    retry_needed = False
    if packages and cfg.get("mode") in {"download", "approve"}:
        wait_reasons = _guard_reasons(cfg, runner)
        if wait_reasons:
            download_note = "Download waiting: " + "; ".join(wait_reasons)
            retry_needed = True
        else:
            progress.start_activity("downloading", "Downloading", packages)
            ok, download_note = download.download_system(packages, runner=runner, dry_run=dry_run)
            progress.finish_activity(ok=ok, detail=download_note)
            if ok:
                state["last_download"] = iso()
            elif cfg.get("mode") == "download":
                notify.send(cfg, "Download skipped", download_note, event="check_failed", runner=runner)
                retry_needed = "sudo -n" in download_note or "helper" in download_note
            else:
                download_note = download_note + " The update can still be installed later."

    detail_parts = [note]
    if extra_bits:
        detail_parts.append("Also pending: " + ", ".join(extra_bits) + ".")
    if blocked:
        detail_parts.extend(blocked)
    detail_parts.extend(held_notes)
    if download_note:
        detail_parts.append(download_note)
    if state["news"]:
        detail_parts.append("New Arch news is available; read it before updating.")
    if cfg.get("mode") == "notify":
        detail_parts.append("Notify-only is on. Approve when you want Omarchy to install.")
    label = "Updates ready" if count else "Notices"
    color = "orange" if risk in {"medium", "high"} or blocked or retry_needed else "blue"
    if count == 0:
        color = "gray"
        label = "No system updates"
    notify.send(cfg, label, " ".join(detail_parts)[:300], event="ready", runner=runner)
    _clear_cancel_flag()
    progress.set_idle(str(cfg.get("mode") or "notify"))
    return _set(
        state,
        phase="ready" if count else "idle",
        color=color,
        label=label,
        detail=" ".join(detail_parts),
        waiting_for=[],
        cancel_requested=False,
        retry_needed=retry_needed,
        pending_count=count,
        approved_at="",
        firmware_pending=len(firmware),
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
        if not state.get("checked"):
            print("No check has run yet. Run: omarchy-safe-update check")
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
        _clear_cancel_flag()
        state["cancel_requested"] = False
        reviewed_check = state.get("last_check") or ""
        reviewed_packages = list(state.get("packages") or [])
        if state.get("detail") == "Cancelled. Nothing was installed.":
            state["detail"] = "Updates ready. Approve when you want Omarchy to install."
        save_state(state)
    if not assume_yes:
        ask = confirmer or (lambda text: input(text).strip().lower() in {"y", "yes"})
        if not ask(prompt):
            print("Cancelled.")
            return load_state()
    with exclusive_lock():
        state = load_state()
        if _cancel_requested() or state.get("cancel_requested") or state.get("detail") == "Cancelled. Nothing was installed.":
            return _cancelled_before_install(state)
        if state.get("phase") not in {"ready", "waiting", "failed"}:
            print(state.get("detail") or "Nothing to approve.")
            return state
        if (state.get("last_check") or "") != reviewed_check or list(state.get("packages") or []) != reviewed_packages:
            print("The update list changed while approval was open. Review it and approve again.")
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
            retry_needed=False,
        )
    if _approval_expired(cfg, state):
        return _set(
            state,
            phase="ready",
            color="blue",
            label="Updates ready",
            detail="Approval expired. Approve again when you are ready.",
            approved_at="",
            retry_needed=False,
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
            retry_needed=True,
        )
    return _install(cfg, state, dry_run=dry_run, runner=runner)


def omarchy_update_argv() -> list[str]:
    """Current Omarchy accepts `omarchy update` and `omarchy update -y`, not --noconfirm."""
    override = os.environ.get("OSU_OMARCHY_UPDATE")
    if override:
        return [override]
    return ["omarchy", "update"]


def _install(
    cfg: dict[str, Any],
    state: dict[str, Any],
    *,
    dry_run: bool,
    runner: Runner,
) -> dict[str, Any]:
    if _cancel_requested():
        return _cancelled_before_install(state)

    _set(
        state,
        phase="preparing",
        color="orange",
        label="Preparing",
        detail="Preparing the update. You can still cancel.",
    )

    if cfg["backup"]["require_snapshot"]:
        ok, detail = snapshot.snapshot_support(runner)
        if not ok:
            notify.send(cfg, "Update stopped", detail, event="snapshot_missing", runner=runner)
            return _set(
                state,
                phase="failed",
                color="orange",
                label="Stopped",
                detail=detail,
                retry_needed=False,
            )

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
        return _set(
            state,
            phase="failed",
            color="orange",
            label="Stopped",
            detail=detail,
            retry_needed=False,
        )

    if _cancel_requested():
        return _cancelled_before_install(state)

    _set(
        state,
        phase="installing",
        color="orange",
        label="Installing",
        detail="Omarchy's own update is running. Type your password in that window.",
        backup_id=backup_id,
        waiting_for=[],
        retry_needed=False,
    )
    append_history({"event": "install_start", "backup_id": backup_id, "dry_run": dry_run})

    argv = omarchy_update_argv()
    if argv != [os.environ.get("OSU_OMARCHY_UPDATE")] and not which("omarchy") and not os.environ.get("OSU_OMARCHY_UPDATE"):
        detail = "omarchy update was not found."
        return _set(state, phase="failed", color="orange", label="Failed", detail=detail)

    if _cancel_requested():
        return _cancelled_before_install(state)

    if dry_run:
        print("dry-run: would run:", " ".join(argv))
        code = 0
    else:
        print("Starting Omarchy's update. Type your password if asked. This updater never stores it.")
        # No timeout: never kill an update that has already started.
        package_names = [str(line).split()[0] for line in (state.get("packages") or []) if str(line).strip()]
        progress.start_activity("installing", "Installing", package_names)
        code = run_passthrough(argv, on_line=progress.feed_line)
        progress.finish_activity(
            ok=code == 0,
            detail="Omarchy update finished." if code == 0 else f"omarchy update exited with status {code}.",
        )

    category_error = ""
    if code == 0 and not dry_run and not os.environ.get("OSU_OMARCHY_UPDATE"):
        ok, category_detail = _run_separate_category_updates(cfg, dry_run=False)
        if not ok:
            category_error = category_detail

    if code != 0:
        detail = f"omarchy update exited with status {code}."
        notify.send(cfg, "Update failed", detail, event="install_failed", runner=runner)
        append_history({"event": "install_failed", "code": code})
        state.pop("category_error", None)
        progress.set_idle(str(cfg.get("mode") or "notify"))
        return _set(state, phase="failed", color="orange", label="Failed", detail=detail)

    _set(state, phase="health", color="orange", label="Checking health", detail="Running health checks.")
    results = health.run_checks(cfg, baseline=baseline, runner=runner)
    state["health"] = results
    failed = [item for item in results if not item.get("ok")]
    append_history({"event": "health", "failed": [item["name"] for item in failed]})
    state.pop("category_error", None)
    if category_error or failed:
        parts = []
        if category_error:
            parts.append(category_error)
        if failed:
            parts.append("Health checks failed: " + ", ".join(item["name"] for item in failed))
        detail = " ".join(parts)
        event = "health_failed" if failed else "install_failed"
        notify.send(cfg, "Update needs attention", detail, event=event, runner=runner)
        print(detail)
        print(snapshot.rollback_instructions())
        progress.set_idle(str(cfg.get("mode") or "notify"))
        return _set(
            state,
            phase="failed",
            color="orange",
            label="Needs attention",
            detail=detail + " Rollback is available.",
            last_result="health_failed" if failed else "category_failed",
        )
    notify.send(cfg, "Update finished", "Health checks passed.", event="done", runner=runner)
    _clear_cancel_flag()
    firmware_pending = int(state.get("firmware_pending") or 0)
    leftover = _kept_notices(state, cfg)
    notice_bits = []
    if leftover.get("plugins"):
        notice_bits.append(_held_note(len(leftover["plugins"]), "plugin"))
    if leftover.get("themes"):
        notice_bits.append(_held_note(len(leftover["themes"]), "theme"))
    if firmware_pending:
        detail = (
            "The last update finished and health checks passed. "
            f"{firmware_pending} firmware update(s) still need: omarchy update firmware"
        )
        if notice_bits:
            detail = detail + " " + " ".join(notice_bits)
        progress.set_idle(str(cfg.get("mode") or "notify"))
        return _set(
            state,
            phase="idle",
            color="gray",
            label="Notices",
            detail=detail,
            packages=[],
            categories=_kept_notices(state, cfg),
            pending_count=0,
            approved_at="",
            last_result="ok",
            waiting_for=[],
            retry_needed=False,
        )
    progress.set_idle(str(cfg.get("mode") or "notify"))
    detail = "The last update finished and health checks passed."
    if notice_bits:
        detail = detail + " " + " ".join(notice_bits)
    return _set(
        state,
        phase="idle",
        color="gray",
        label="Notices" if notice_bits else "No updates",
        detail=detail,
        packages=[],
        categories=leftover,
        pending_count=0,
        approved_at="",
        last_result="ok",
        waiting_for=[],
        retry_needed=False,
    )


def _kept_notices(state: dict[str, Any], cfg: dict[str, Any] | None = None) -> dict[str, Any]:
    """Keep lists that this update did not install."""
    categories = dict(state.get("categories") or {})
    cats = (cfg or {}).get("categories") or {}
    categories["system"] = []
    for key in ("aur", "mise", "flatpak", "snap"):
        categories[key] = []
    if cats.get("plugins"):
        categories["plugins"] = []
    if cats.get("themes"):
        categories["themes"] = []
    return categories


def _clear_cancel_flag() -> None:
    try:
        cancel_flag().unlink(missing_ok=True)
    except OSError:
        pass


def _cancel_requested() -> bool:
    flag = cancel_flag()
    if flag.is_file():
        return True
    state = load_state()
    return bool(state.get("cancel_requested"))


def _cancelled_before_install(state: dict[str, Any]) -> dict[str, Any]:
    _clear_cancel_flag()
    return _set(
        state,
        phase="ready" if state.get("pending_count") else "idle",
        color="blue" if state.get("pending_count") else "gray",
        label="Updates ready" if state.get("pending_count") else "No updates",
        detail="Cancelled. Nothing was installed.",
        waiting_for=[],
        approved_at="",
        cancel_requested=False,
        retry_needed=False,
    )


def _run_separate_category_updates(cfg: dict[str, Any], *, dry_run: bool) -> tuple[bool, str]:
    cats = cfg["categories"]
    commands: list[list[str]] = []
    if cats.get("flatpak") and which("flatpak"):
        commands.append(["flatpak", "update", "-y"])
    if cats.get("snap") and which("snap"):
        commands.append(["snap", "refresh"])
    if cats.get("plugins") and which("omarchy"):
        commands.append(["omarchy", "plugin", "update"])
    if cats.get("themes") and which("omarchy"):
        commands.append(["omarchy", "theme", "update"])
    if cats.get("firmware") or cfg.get("firmware_pending"):
        print("Firmware updates stay a separate Omarchy step. Run: omarchy update firmware")
    for argv in commands:
        if dry_run:
            print("dry-run: would run:", " ".join(argv))
            continue
        print("Updating", argv[0], "...")
        code = run_passthrough(argv)
        if code != 0:
            return False, f"{' '.join(argv)} exited with status {code}."
    return True, ""


def cancel() -> dict[str, Any]:
    ensure_private_dir(state_dir())
    cancel_flag().write_text("1\n", encoding="utf-8")
    try:
        with exclusive_lock(timeout=2):
            state = load_state()
            if state.get("phase") == "installing":
                _clear_cancel_flag()
                print("Omarchy's update has already started and cannot be cancelled from here.")
                return state
            if state.get("phase") in {"waiting", "ready", "preparing"}:
                return _cancelled_before_install(state)
            _clear_cancel_flag()
            print("Nothing to cancel. Installation has not started.")
            return state
    except TimeoutError:
        print("Cancel requested. The update will stop if it has not started yet.")
        return load_state()


def pause(until: str = "") -> dict[str, Any]:
    with exclusive_lock():
        state = load_state()
        stamp = ""
        if until in {"", "until-resumed"}:
            stamp = ""
        elif until in {"1d", "day"}:
            stamp = iso(utcnow() + timedelta(days=1))
        elif until in {"1w", "week"}:
            stamp = iso(utcnow() + timedelta(days=7))
        else:
            print("Pause accepts 1d, 1w, or no duration. Updates were not paused.")
            state["pause_ok"] = False
            return state
        state["pause_ok"] = True
        if state.get("phase") == "paused" and isinstance(state.get("paused_from"), dict):
            paused_from = state["paused_from"]
        else:
            paused_from = {
                "phase": state.get("phase"),
                "label": state.get("label"),
                "color": state.get("color"),
                "detail": state.get("detail"),
                "last_result": state.get("last_result"),
                "approved_at": state.get("approved_at"),
            }
        return _set(
            state,
            phase="paused",
            color="gray",
            label="Paused",
            detail="Updates are paused." + (f" Until {stamp}." if stamp else ""),
            paused_until=stamp,
            paused_from=paused_from,
            approved_at="",
        )


def resume() -> dict[str, Any]:
    with exclusive_lock():
        state = load_state()
        label = "Not checked yet" if not state.get("checked") else "No updates"
        detail = (
            "Updates resumed. The next check will look for new packages."
            if state.get("checked")
            else "Updates resumed. No check has run yet."
        )
        return _set(
            state,
            phase="idle",
            color="gray",
            label=label,
            detail=detail,
            paused_until="",
            approved_at="",
        )


def open_approval_terminal() -> int:
    from osu.launch import installed_command, open_terminal

    return open_terminal([installed_command(), "approve"])
