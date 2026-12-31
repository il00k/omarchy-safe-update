"""Update flow: check, optional download, approve, wait, backup, omarchy update, health."""

from __future__ import annotations

import os
import sys
from datetime import datetime, timedelta
from typing import Any, Callable

from osu import (
    atomic,
    backup,
    check,
    conditions,
    download,
    health,
    news,
    notify,
    preflight,
    progress,
    recovery,
    snapshot,
    timer,
    updatelog,
)
from osu.paths import cancel_flag, ensure_private_dir, state_dir
from osu.risk import classify
from osu.runner import Result, run, run_passthrough, scrubbed_env, which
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

# Omarchy's firmware updater. This app never runs it.
FIRMWARE_COMMAND = "omarchy-update-firmware"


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
        if _interrupted(state, runner):
            return state
        if retry and not state.get("retry_needed") and state.get("phase") != "waiting":
            timer.sync_retry_timer(False)
            return state
        if state.get("phase") == "waiting" and state.get("approved_at"):
            # A timer never installs: it only reports when the wait is over.
            return _continue_waiting(cfg, state, dry_run=dry_run, runner=runner, interactive=False)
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
        if _interrupted(state, runner):
            return state
        state["approved_at"] = ""
        return _check_and_download(cfg, state, dry_run=dry_run, runner=runner)


def _guard_reasons(cfg: dict[str, Any], runner: Runner) -> list[str]:
    return conditions.evaluate_wait(cfg, runner=runner)


def _preflight(cfg: dict[str, Any], state: dict[str, Any], runner: Runner) -> list[str]:
    """Run pre-flight checks, store them, and return the blocking reasons."""
    results = preflight.run_preflight(cfg, runner=runner)
    _record_snapshot_plan(cfg, state)
    state["preflight"] = results
    state["preflight_ok"] = not any(item["blocking"] for item in results)
    return preflight.blocking_reasons(results)


def _record_snapshot_plan(cfg: dict[str, Any], state: dict[str, Any]) -> dict[str, Any]:
    """Store whether Omarchy's own snapshot will be taken. Runs nothing as root."""
    plan = snapshot.snapshot_plan()
    require = bool(cfg["backup"]["require_snapshot"])
    state["snapshot_strategy"] = plan["strategy"] if plan["configured"] or require else "skipped"
    state["snapshot_configured"] = plan["configured"]
    state["snapshot_detail"] = plan["detail"]
    return plan


def _merge_reasons(reasons: list[str], preflight_reasons: list[str]) -> list[str]:
    reasons = list(reasons)
    for reason in preflight_reasons:
        # The battery wait already says this in its own words.
        if reason.startswith("on battery") and "the computer is on battery" in reasons:
            continue
        reasons.append(reason)
    return reasons


def _interrupted(state: dict[str, Any], runner: Runner) -> bool:
    """Record leftover update state. True when an update was cut off mid-way.

    Callers hold this app's lock, so a stored update phase cannot be live.
    """
    if state.get("phase") == "preparing":
        # Cut off during the backup, before omarchy update started. Nothing
        # was installed, so no pacman recovery is needed.
        _set(
            state,
            phase="ready" if int(state.get("pending_count") or 0) > 0 else "idle",
            color="blue" if int(state.get("pending_count") or 0) > 0 else "gray",
            label="Updates ready" if int(state.get("pending_count") or 0) > 0 else "No updates",
            detail="The last update stopped before Omarchy's update started. Nothing was installed.",
            approved_at="",
            waiting_for=[],
            retry_needed=False,
        )
    found = recovery.detect(state, runner)
    state["recovery"] = found
    if not found["stuck_phase"]:
        return False
    if state.get("phase") == "failed" and state.get("last_result") == "interrupted":
        save_state(state)
        return True
    _set(
        state,
        phase="failed",
        color="orange",
        label="Interrupted",
        detail=found["summary"] + " Run: omarchy-safe-update recover",
        last_result="interrupted",
        approved_at="",
        waiting_for=[],
        retry_needed=False,
    )
    return True


def _news_since(state: dict[str, Any]) -> datetime | None:
    """Arch news newer than this needs reading before the next update.

    The cutoff only moves after an update whose news check reached the feed,
    so posts missed while the feed was unreachable still block. Only states
    saved before the cutoff existed fall back to the last update time.
    """
    if "arch_news_cutoff_at" in state:
        return parse_iso(state.get("arch_news_cutoff_at") or "")
    return parse_iso(state.get("last_update_at") or "")


def _apply_news(state: dict[str, Any], result: dict[str, Any], checked_at: str) -> None:
    """Store a news gate result without dropping an earlier unacknowledged block."""
    acknowledged = set(state.get("arch_news_acknowledged_ids") or [])
    state.update(news.carry_forward(result, state, acknowledged))
    if not state.get("arch_news_offline"):
        state["arch_news_checked_at"] = checked_at


def _refresh_news(state: dict[str, Any]) -> None:
    """Check the Arch news feed again. A failed refresh never clears a known block."""
    checked_at = iso()
    result = check.arch_news(_news_since(state), set(state.get("arch_news_acknowledged_ids") or []))
    _apply_news(state, result, checked_at)


def _print_news_offline(state: dict[str, Any]) -> None:
    if state.get("arch_news_offline") or state.get("arch_news_warning"):
        print("WARNING: " + news.safe_text(
            state.get("arch_news_warning")
            or "Arch news could not be checked. Read https://archlinux.org/news/ before updating."
        ))


def _late_news_refresh(state: dict[str, Any]) -> list[dict[str, Any]]:
    """Recheck the news after the prompt and return the posts that block.

    The user already read the earlier warning, so a feed that only now
    became unreachable is reported again before anything installs.
    """
    _refresh_news(state)
    blocking = news.blocking_items(state)
    if not blocking and state.get("arch_news_offline"):
        _print_news_offline(state)
    return blocking


def _news_blocked_approval(state: dict[str, Any], items: list[dict[str, Any]]) -> dict[str, Any]:
    """Blocking news at approval drops any approval and any wait that depended on it."""
    print(_news_block_message(items))
    _print_news_items(items)
    changes: dict[str, Any] = {"approved_at": "", "retry_needed": False, "waiting_for": []}
    if state.get("phase") in {"waiting", "ready"}:
        pending = int(state.get("pending_count") or 0) > 0
        changes.update(
            phase="ready" if pending else "idle",
            color="orange",
            label="Updates ready" if pending else "Notices",
            detail=f"{_news_block_message(items)} Nothing was installed.",
        )
    return _set(state, **changes)


def _advance_news_cutoff(state: dict[str, Any], before: datetime | None) -> None:
    """After an update, move the news cutoff to the last check that reached the feed.

    before is the cutoff from before the update. Nothing moves when the last
    check was offline: a post published during the outage was never seen, so
    it must still be in the next check's window. An empty cutoff means the
    standard lookback window.
    """
    cutoff = before
    checked = parse_iso(state.get("arch_news_checked_at") or "")
    if not state.get("arch_news_offline") and checked is not None and (cutoff is None or checked > cutoff):
        cutoff = checked
    state["arch_news_cutoff_at"] = iso(cutoff) if cutoff is not None else ""


def _check_and_download(
    cfg: dict[str, Any],
    state: dict[str, Any],
    *,
    dry_run: bool,
    runner: Runner,
) -> dict[str, Any]:
    _set(
        state,
        phase="checking",
        color="gray",
        label="Checking…",
        detail="Looking for updates.",
        # A new check starts a new cycle; the last update's result is in history.
        update_warnings=[],
        failure_reason="",
        update_exit_code=None,
        packages_changed=None,
    )
    progress.start_activity("checking", "Checking…")
    news_checked_at = iso()
    report = check.collect(
        cfg,
        runner,
        last_update=_news_since(state),
        acknowledged_news=set(state.get("arch_news_acknowledged_ids") or []),
    )
    packages = check.pending_install_packages(report)
    count = check.pending_count(cfg, report)
    blocked = check.combined_update_blocked(cfg, report)
    held_notes = []
    firmware = check.firmware_notices(report)
    if firmware:
        held_notes.append(
            f"{len(firmware)} firmware update(s) available. Run: {FIRMWARE_COMMAND}"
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
    state["pending_items"] = check.pending_items(cfg, report)
    state["reboot_needed"] = any(item["reboot_needed"] for item in state["pending_items"])
    _apply_news(state, report["arch_news"], news_checked_at)
    preflight_reasons = _preflight(cfg, state, runner)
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
        wait_reasons = _merge_reasons(_guard_reasons(cfg, runner), preflight_reasons)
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
    blocking_news = news.blocking_items(state)
    if blocking_news:
        detail_parts.append(_news_block_message(blocking_news))
    elif state["news"]:
        detail_parts.append("New Arch news is available; read it before updating.")
    if state.get("arch_news_warning"):
        detail_parts.append(state["arch_news_warning"])
    if cfg.get("mode") == "notify":
        detail_parts.append("Notify-only is on. Approve when you want Omarchy to install.")
    label = "Updates ready" if count else "Notices"
    color = "orange" if risk in {"medium", "high"} or blocked or retry_needed or blocking_news else "blue"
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
        if _interrupted(state, runner):
            _print_recovery(state["recovery"])
            return state
        if state["recovery"]["detected"]:
            _print_recovery(state["recovery"])
            save_state(state)
            return state
        if state.get("phase") not in {"ready", "waiting", "failed"}:
            print(news.safe_text(state.get("detail")) or "Nothing to approve.")
            return state
        # A post published since the last check must block this approval too.
        _refresh_news(state)
        blocking_news = news.blocking_items(state)
        if blocking_news:
            return _news_blocked_approval(state, blocking_news)
        save_state(state)
        print(news.safe_text(state.get("label")))
        print(news.safe_text(state.get("detail")))
        if state.get("packages"):
            print("Packages:")
            for line in state["packages"][:40]:
                print(f"  {news.safe_text(line, 300)}")
            extra = len(state["packages"]) - 40
            if extra > 0:
                print(f"  ... and {extra} more")
        if state.get("news"):
            print("Arch news:")
            for title in state["news"]:
                print(f"  {news.safe_text(title, 200)}")
        _print_news_offline(state)
        plan = _record_snapshot_plan(cfg, state)
        if plan["configured"]:
            print("Snapshot: " + plan["detail"])
        else:
            print("Warning: " + plan["detail"])
            if cfg["backup"]["require_snapshot"]:
                print("The install will stop while backup.require_snapshot = true.")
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
            print(news.safe_text(state.get("detail")) or "Nothing to approve.")
            return state
        if (state.get("last_check") or "") != reviewed_check or list(state.get("packages") or []) != reviewed_packages:
            print("The update list changed while approval was open. Review it and approve again.")
            return state
        # A post published while the prompt was open must block this approval too.
        blocking_news = _late_news_refresh(state)
        if blocking_news:
            return _news_blocked_approval(state, blocking_news)
        # A cancel sent while the news was being fetched still wins.
        if _cancel_requested():
            return _cancelled_before_install(state)
        state["approved_at"] = iso()
        state["cancel_requested"] = False
        save_state(state)
        # Keep the lock: nothing may change the state between yes and the install.
        return _continue_waiting(cfg, state, dry_run=dry_run, runner=runner, interactive=True)


def _approval_expired(cfg: dict[str, Any], state: dict[str, Any]) -> bool:
    approved = parse_iso(state.get("approved_at") or "")
    if not approved:
        return True
    hours = int(cfg["approval"]["expires_hours"])
    return utcnow() - approved > timedelta(hours=hours)


def _interactive_terminal() -> bool:
    """True only when a person sits at this process's terminal and can answer sudo."""
    try:
        return bool(sys.stdin) and sys.stdin.isatty()
    except (AttributeError, ValueError, OSError):
        return False


def _continue_waiting(
    cfg: dict[str, Any],
    state: dict[str, Any],
    *,
    dry_run: bool,
    runner: Runner,
    interactive: bool,
) -> dict[str, Any]:
    if _paused(state):
        # A pause always wins; never turn it back into a ready or waiting state.
        if interactive:
            print("Updates are paused.")
        return state
    if state.get("cancel_requested") or cancel_flag().is_file():
        _clear_cancel_flag()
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
    reasons = _merge_reasons(_guard_reasons(cfg, runner), _preflight(cfg, state, runner))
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
    if not interactive:
        return _ready_for_approval(cfg, state, runner)
    return _install(cfg, state, dry_run=dry_run, runner=runner)


def _ready_for_approval(cfg: dict[str, Any], state: dict[str, Any], runner: Runner) -> dict[str, Any]:
    """The wait is over, but installing needs the user at the approval terminal.

    Background runs never start the update and never ask sudo for a password.
    """
    detail = "The wait is over. Open the approval window and approve again to install."
    notify.send(cfg, "Ready to install", detail, event="ready", runner=runner)
    pending = int(state.get("pending_count") or 0) > 0
    return _set(
        state,
        phase="ready" if pending else "idle",
        color="orange" if state.get("risk") in {"medium", "high"} else ("blue" if pending else "gray"),
        label="Ready to install" if pending else "No updates",
        detail=detail,
        approved_at="",
        waiting_for=[],
        retry_needed=False,
    )


OMARCHY_UPDATE_ARGV = ("omarchy", "update", "-y")

# A caller's leftovers must not make omarchy update skip its own transcript,
# reuse another run's lock, or start inside the conflict handler.
UPDATE_ENV_DROP = (
    "OMARCHY_UPDATE_LOGGED",
    "OMARCHY_UPDATE_LOCK_FD",
    "OMARCHY_UPDATE_CONFLICT",
    "OMARCHY_UPDATE_INTERACTIVE",
    "OMARCHY_UPDATE_RETRY",
)

SIGNAL_EXITS = {
    129: "hung up (its terminal closed)",
    130: "interrupted",
    143: "terminated",
    -1: "hung up (its terminal closed)",
    -2: "interrupted",
    -15: "terminated",
    -9: "killed",
}


def omarchy_update_argv() -> list[str]:
    """`-y` skips Omarchy's own start prompt; this app's approval is the only one."""
    return list(OMARCHY_UPDATE_ARGV)


def omarchy_update_env() -> dict[str, str]:
    env = scrubbed_env()
    for key in UPDATE_ENV_DROP:
        env.pop(key, None)
    # Unattended, omarchy-update-restart prints "reboot later" instead of
    # offering a reboot that would end this process before the health checks.
    env["OMARCHY_UPDATE_UNATTENDED"] = "1"
    return env


BOOT_DO_NOT_REBOOT = "Do not reboot until omarchy update completes."


def failure_reason(code: int, outcome: dict[str, Any]) -> str:
    """The exact reason omarchy update stopped, as far as its logs show it."""
    status = f"omarchy update exited with status {code}."
    if outcome.get("boot_unverified"):
        # First: packages already changed, and a reboot now may not boot.
        return (
            "Omarchy could not verify the updated boot files. " + BOOT_DO_NOT_REBOOT + " " + status
        )
    if outcome.get("conflict"):
        return (
            "A package conflict stopped the update: pacman needs you to choose which package to keep. "
            "Run omarchy update in a terminal to answer it. " + status
        )
    if outcome.get("already_running"):
        return "Another Omarchy update was already running. " + status
    if outcome.get("free_space"):
        return "Omarchy's update needs at least 10 GiB free on /. " + status
    if code in SIGNAL_EXITS:
        return f"omarchy update was {SIGNAL_EXITS[code]} before it finished. " + status
    return status


def _install(
    cfg: dict[str, Any],
    state: dict[str, Any],
    *,
    dry_run: bool,
    runner: Runner,
) -> dict[str, Any]:
    if not _interactive_terminal():
        # Defence in depth: only the approval terminal may start the update.
        print("Installing needs the approval terminal. Run: omarchy-safe-update approve")
        return _ready_for_approval(cfg, state, runner)
    if _cancel_requested():
        return _cancelled_before_install(state)

    # "preparing" lasts through the backup. Nothing in it touches pacman, so an
    # interrupt here needs no pacman recovery.
    _set(
        state,
        phase="preparing",
        color="orange",
        label="Preparing",
        detail="Preparing the update. You can still cancel.",
    )

    plan = snapshot.snapshot_plan()
    require = bool(cfg["backup"]["require_snapshot"])
    state.update(
        snapshot_strategy=plan["strategy"] if plan["configured"] or require else "skipped",
        snapshot_configured=plan["configured"],
        snapshot_detail=plan["detail"],
        # Set only once a new snapshot is seen, so rollback is never claimed without one.
        snapshot_taken=False,
        snapshot_number=None,
        snapshot_status="",
        snapshot_source="",
        snapshot_boot_entry_missing=False,
        update_exit_code=None,
        packages_changed=None,
        failure_reason="",
        update_warnings=[],
    )
    if not plan["configured"]:
        if require:
            return _snapshot_stopped(
                cfg,
                state,
                plan["detail"] + " Or set backup.require_snapshot = false to update without one.",
                runner,
            )
        print("Warning: " + plan["detail"])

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
            approved_at="",
            retry_needed=False,
        )
    state["backup_id"] = backup_id

    if _cancel_requested():
        return _cancelled_before_install(state)

    argv = omarchy_update_argv()
    if not which(argv[0]):
        detail = "omarchy update was not found. Nothing was installed."
        return _set(state, phase="failed", color="orange", label="Failed", detail=detail, approved_at="")

    if _cancel_requested():
        return _cancelled_before_install(state)

    # A post published during the backup must still stop the update before
    # omarchy update starts.
    blocking_news = _late_news_refresh(state)
    if blocking_news:
        return _news_stopped(cfg, state, blocking_news)

    # Last chance to cancel, after the news fetch, before the install phase is
    # saved and omarchy update starts.
    if _cancel_requested():
        return _cancelled_before_install(state)

    # The baselines come first, so the lock checks below are the last thing
    # before omarchy update starts.
    snapshots_before = {} if dry_run else snapshot.root_snapshots(runner)
    transcript_before = updatelog.mark(updatelog.OMARCHY_UPDATE_LOG)
    pacman_before = updatelog.mark(updatelog.PACMAN_LOG)

    # Preflight ran before the backup and the news fetch. Another update, or
    # any pacman transaction, that took its lock since then must stop this one
    # before it starts, so its package changes and snapshot are never read as
    # this run's.
    lock = preflight.check_update_lock()
    if not lock["blocking"]:
        lock = preflight.check_pacman_lock(runner)
    if lock["blocking"]:
        detail = f"Stopped before omarchy update started: {lock['detail']}. Nothing was installed."
        notify.send(cfg, "Update stopped", detail, event="install_failed", runner=runner)
        append_history({"event": "install_failed", "code": None, "reason": lock["detail"], "packages_changed": False})
        print(detail)
        progress.set_idle(str(cfg.get("mode") or "notify"))
        return _set(
            state,
            phase="failed",
            color="orange",
            label="Stopped",
            detail=detail,
            approved_at="",
            last_result="install_failed",
            packages_changed=False,
            retry_needed=False,
        )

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
    if dry_run:
        print("dry-run: would run:", " ".join(argv))
        code = 0
        outcome = updatelog.analyze("", "")
    else:
        if plan["configured"]:
            print("Omarchy takes a snapshot first.")
        print("Starting Omarchy's update. Type your password if asked. This updater never stores it.")
        # No timeout: never kill an update that has already started.
        package_names = [str(line).split()[0] for line in (state.get("packages") or []) if str(line).strip()]
        progress.start_activity("installing", "Installing", package_names)
        terminal = updatelog.TerminalTail()

        def on_line(line: str) -> None:
            terminal.feed(line)
            progress.feed_line(line)

        code = run_passthrough(argv, env=omarchy_update_env(), on_line=on_line)
        progress.finish_activity(
            ok=code == 0,
            detail="Omarchy update finished." if code == 0 else f"omarchy update exited with status {code}.",
        )
        outcome = updatelog.analyze(
            updatelog.read_since(updatelog.OMARCHY_UPDATE_LOG, transcript_before, owner=os.getuid(), truncated=True),
            updatelog.read_since(updatelog.PACMAN_LOG, pacman_before),
            terminal.text(),
            terminal_truncated=terminal.truncated,
        )
        if code != 0 and outcome.get("already_running") and not outcome.get("boot_unverified"):
            # This run never got the lock, so any pacman.log change belongs to
            # the other, still running update: never health-check or claim it.
            outcome["packages_changed"] = False
            # A snapshot taken now is the other update's, never this run's.
            verdict = {
                "status": "not_taken",
                "taken": False,
                "number": None,
                "source": "",
                "detail": "Another Omarchy update held the lock, so this run took no snapshot.",
            }
        else:
            verdict = snapshot.verify_taken(
                snapshots_before,
                snapshot.root_snapshots(runner),
                outcome,
                configured=plan["configured"],
            )
        state.update(
            snapshot_taken=verdict["taken"],
            snapshot_number=verdict["number"],
            snapshot_status=verdict["status"],
            snapshot_source=verdict["source"],
            snapshot_detail=verdict["detail"],
            snapshot_boot_entry_missing=bool(outcome.get("snapshot_boot_entry_failed")),
        )
        append_history({"event": "snapshot", **verdict})

    # Stopped before any package changed (refused the lock, interrupted at the
    # password prompt): no snapshot was due, so none is reported missing.
    # Unverified boot files are never "nothing was installed": they go on to
    # the health checks, the rollback note, and clearing the reboot prompt.
    stopped_early = code != 0 and outcome["packages_changed"] is False and not outcome.get("boot_unverified")
    if not dry_run and plan["configured"] and state.get("snapshot_status") != "taken" and not stopped_early:
        # Configured Snapper yet no snapshot seen: never a clean success.
        outcome["warnings"].insert(0, str(state.get("snapshot_detail") or ""))
    reason = failure_reason(code, outcome) if code != 0 else ""
    state.update(
        update_exit_code=code,
        packages_changed=outcome["packages_changed"],
        failure_reason=reason,
        update_warnings=list(outcome["warnings"]),
    )

    if stopped_early:
        # pacman.log shows this run changed no package, so nothing was installed.
        detail = f"{reason} Nothing was installed."
        notify.send(cfg, "Update failed", detail, event="install_failed", runner=runner)
        append_history({"event": "install_failed", "code": code, "reason": reason, "packages_changed": False})
        print(detail)
        state.pop("category_error", None)
        progress.set_idle(str(cfg.get("mode") or "notify"))
        return _set(
            state,
            phase="failed",
            color="orange",
            label="Package conflict" if outcome.get("conflict") else "Failed",
            detail=detail,
            approved_at="",
            last_result="install_failed",
        )
    if code != 0:
        # Packages changed (or pacman.log could not be read or attributed), so the system
        # may be half-updated: check its health and point at the rollback.
        append_history(
            {
                "event": "install_failed",
                "code": code,
                "reason": reason,
                "packages_changed": outcome["packages_changed"],
            }
        )

    category_error = ""
    if code == 0 and not dry_run:
        ok, category_detail = _run_separate_category_updates(cfg, dry_run=False)
        if not ok:
            category_error = category_detail

    if code == 0:
        updated = list(state.get("packages") or [])
        if cfg["categories"].get("aur"):
            # omarchy update installs AUR packages too; an AUR kernel or driver needs a restart as well.
            updated.extend(str(line) for line in (state.get("categories") or {}).get("aur") or [])
    else:
        # Only what pacman.log shows this run changed, never the planned list,
        # and every change, not just the first ones kept for display.
        updated = [] if outcome.get("changes_unattributed") else list(outcome.get("changed_names") or [])
    if not dry_run:
        if code == 0:
            _advance_news_cutoff(state, _news_since(state))
        else:
            # A failed update reads no news forward. A state saved before the
            # cutoff existed falls back to last_update_at, so pin that cutoff
            # before last_update_at moves past posts nobody has read.
            state.setdefault("arch_news_cutoff_at", state.get("last_update_at") or "")
        state["last_update_at"] = iso()
    _set(state, phase="health", color="orange", label="Checking health", detail="Running health checks.")
    results = health.run_checks(cfg, baseline=baseline, runner=runner)
    state["health"] = results
    report = health.post_update_report(
        results,
        updated=updated,
        pacnew_before=list(baseline.get("pacnew_files") or []),
        runner=runner,
    )
    if outcome.get("boot_unverified"):
        # Like omarchy update, never invite a reboot into unverified boot files.
        report["reboot_needed"] = False
        report["reboot_detail"] = "do not reboot until omarchy update completes"
    state.update(report)
    if code == 0:
        state["pending_items"] = []
    after_notes = _after_update_notes(report)
    failed = [item for item in results if not item.get("ok")]
    append_history({"event": "health", "failed": [item["name"] for item in failed]})
    if outcome["warnings"]:
        append_history({"event": "update_warnings", "warnings": list(outcome["warnings"])})
    state.pop("category_error", None)
    if code != 0 or category_error or failed:
        parts = []
        if code != 0:
            parts.append(reason)
            if outcome.get("changes_unattributed"):
                parts.append(
                    "pacman.log shows package changes this run's output does not account for, "
                    "so packages may have changed."
                )
            elif outcome["packages_changed"] is None:
                parts.append("pacman.log could not be read, so packages may have changed.")
            else:
                parts.append(f"{outcome['change_count']} package change(s) were already applied.")
        if category_error:
            parts.append(category_error)
        if failed:
            parts.append("Health checks failed: " + ", ".join(item["name"] for item in failed))
        elif code != 0:
            parts.append("Health checks passed.")
        # Drop the boot warning only when the reason itself already says not to reboot.
        parts.extend(
            line
            for line in outcome["warnings"]
            if not (code != 0 and BOOT_DO_NOT_REBOOT in reason and "verify the boot files" in line)
        )
        detail = " ".join(parts)
        event = "health_failed" if failed else "install_failed"
        notify.send(cfg, "Update needs attention", detail, event=event, runner=runner)
        print(detail)
        rollback_note = _print_rollback(state)
        progress.set_idle(str(cfg.get("mode") or "notify"))
        if code != 0:
            last_result = "install_failed"
        elif failed:
            last_result = "health_failed"
        else:
            last_result = "category_failed"
        return _set(
            state,
            phase="failed",
            color="orange",
            label="Package conflict" if outcome.get("conflict") else "Needs attention",
            detail=" ".join([detail, rollback_note, *after_notes]),
            approved_at="",
            last_result=last_result,
        )
    warned = bool(outcome["warnings"])
    if warned:
        for line in outcome["warnings"]:
            print("Warning: " + line)
    notify.send(
        cfg,
        "Update finished with warnings" if warned else "Update finished",
        " ".join(outcome["warnings"]) if warned else "Health checks passed.",
        event="done",
        runner=runner,
    )
    _clear_cancel_flag()
    firmware_pending = int(state.get("firmware_pending") or 0)
    leftover = _kept_notices(state, cfg)
    notice_bits = []
    if leftover.get("plugins"):
        notice_bits.append(_held_note(len(leftover["plugins"]), "plugin"))
    if leftover.get("themes"):
        notice_bits.append(_held_note(len(leftover["themes"]), "theme"))
    detail = "The last update finished and health checks passed."
    if warned:
        detail = "The last update finished with warnings. Health checks passed. " + " ".join(outcome["warnings"])
    if firmware_pending:
        detail += f" {firmware_pending} firmware update(s) still need: {FIRMWARE_COMMAND}"
    if notice_bits:
        detail = detail + " " + " ".join(notice_bits)
    detail = " ".join([detail, *after_notes])
    if warned:
        label = "Finished with warnings"
    elif notice_bits or firmware_pending:
        label = "Notices"
    else:
        label = "No updates"
    progress.set_idle(str(cfg.get("mode") or "notify"))
    return _set(
        state,
        phase="idle",
        color="orange" if warned else "gray",
        label=label,
        detail=detail,
        packages=[],
        categories=leftover,
        pending_count=0,
        approved_at="",
        last_result="warnings" if warned else "ok",
        waiting_for=[],
        retry_needed=False,
    )


def _print_rollback(state: dict[str, Any]) -> str:
    """Print the rollback steps that match what is known about the snapshot; return a one-line note."""
    number = state.get("snapshot_number") or None
    status = state.get("snapshot_status")
    if state.get("snapshot_taken"):
        print(snapshot.rollback_instructions(number))
        if state.get("snapshot_boot_entry_missing"):
            print("Its systemd-boot entry could not be built, so omarchy snapshot boot may not find it.")
        return snapshot.rollback_note(number)
    if status == "unknown":
        print("This app could not confirm whether Omarchy took a snapshot before the update.")
        print(snapshot.rollback_instructions())
        return "A pre-update snapshot could not be confirmed. " + snapshot.rollback_note()
    note = (
        "No pre-update snapshot was taken, so no snapshot rollback is available. "
        "Restore ~/.config with: omarchy-safe-update restore-config"
    )
    print(note)
    return note


def _snapshot_stopped(cfg: dict[str, Any], state: dict[str, Any], detail: str, runner: Runner) -> dict[str, Any]:
    """Snapper not set up while backup.require_snapshot is on stops the update before it starts."""
    detail = f"{detail} Nothing was installed."
    print(detail)
    notify.send(cfg, "Update stopped", detail, event="snapshot_missing", runner=runner)
    progress.set_idle(str(cfg.get("mode") or "notify"))
    return _set(
        state,
        phase="failed",
        color="orange",
        label="Stopped",
        detail=detail,
        approved_at="",
        retry_needed=False,
    )


def _news_stopped(cfg: dict[str, Any], state: dict[str, Any], items: list[dict[str, Any]]) -> dict[str, Any]:
    """Blocking Arch news found right before install stops the update before it starts."""
    message = _news_block_message(items)
    print(message)
    _print_news_items(items)
    progress.set_idle(str(cfg.get("mode") or "notify"))
    pending = int(state.get("pending_count") or 0) > 0
    return _set(
        state,
        phase="ready" if pending else "idle",
        color="orange",
        label="Updates ready" if pending else "Notices",
        detail=f"{message} Nothing was installed.",
        approved_at="",
        waiting_for=[],
        retry_needed=False,
    )


def _after_update_notes(report: dict[str, Any]) -> list[str]:
    notes = []
    if report["reboot_needed"]:
        notes.append(f"Restart to finish the update: {report['reboot_detail']}.")
    if report["new_pacnew_files"]:
        notes.append(f"{len(report['new_pacnew_files'])} new .pacnew or .pacsave file(s) in /etc need review.")
    return notes


def _news_block_message(items: list[dict[str, Any]]) -> str:
    return (
        f"{len(items)} Arch news post(s) need manual intervention before this update. "
        "Read them, then run: omarchy-safe-update ack-news"
    )


def _print_news_items(items: list[dict[str, Any]]) -> None:
    for item in items:
        print(f"  {news.safe_text(item.get('title'), 200)}")
        link = news.safe_link(item.get("link"))
        if link:
            print(f"    {link}")


def _print_recovery(found: dict[str, Any]) -> None:
    print(found["summary"])
    for step in found["steps"]:
        print(f"  {step}")


def recover(*, runner: Runner = run) -> tuple[int, dict[str, Any]]:
    """Reset stuck local state after an interrupted update. Never touches the pacman lock."""
    try:
        with exclusive_lock(timeout=2):
            state = load_state()
            found = recovery.detect(state, runner)
            state["recovery"] = found
            if found["pacman_running"]:
                print("pacman is running now. Wait for it to finish, then run recover again.")
                save_state(state)
                return 1, state
            if not found["detected"]:
                print("Nothing to recover. No interrupted update was found.")
                save_state(state)
                return 0, state
            _print_recovery(found)
            if found["stuck_phase"]:
                append_history({"event": "recover", "phase": found["stuck_phase"]})
                state["recovery"] = recovery.detect({}, runner)
                _set(
                    state,
                    phase="idle",
                    color="orange" if found["stale_lock"] else "gray",
                    label="Check needed",
                    detail="Recovered from an interrupted update. Finish it with omarchy update, then run a check.",
                    packages=[],
                    pending_items=[],
                    pending_count=0,
                    approved_at="",
                    waiting_for=[],
                    retry_needed=False,
                    last_result="interrupted",
                    update_warnings=[],
                    failure_reason="",
                    update_exit_code=None,
                    packages_changed=None,
                )
                print("Reset this app's update state.")
            else:
                save_state(state)
            if found["stale_lock"]:
                print("The pacman lock is still there. This app never deletes it; remove it with the sudo rm command above.")
                return 1, state
            return 0, state
    except TimeoutError:
        print("An update is running now. Wait for it to finish.")
        return 1, load_state()


def acknowledge_news(
    *,
    assume_yes: bool = False,
    confirmer: Callable[[str], bool] | None = None,
    ids: list[str] | None = None,
) -> tuple[int, dict[str, Any]]:
    """Mark blocking Arch news posts as read so approve can continue.

    With ids, only the blocking posts with those ids are acknowledged. A post
    that arrives later, or any other blocking post, keeps blocking approve.
    """
    wanted = {str(value) for value in ids or [] if str(value).strip()}
    if ids is not None and not wanted:
        print("No Arch news post id was given. Nothing was acknowledged.")
        return 1, load_state()
    with exclusive_lock():
        state = load_state()
        items = news.blocking_items(state)
        if ids is not None:
            unknown = wanted - {item["id"] for item in items}
            items = [item for item in items if item["id"] in wanted]
            if unknown:
                print(f"Ignoring {len(unknown)} id(s) that match no blocking Arch news post.")
            if not items:
                print("None of the given ids match a blocking Arch news post. Nothing was acknowledged.")
                return 1, state
        elif not items:
            print("No Arch news post is waiting for acknowledgement.")
            return 0, state
        print("These Arch news posts ask for manual intervention:")
        _print_news_items(items)
    if not assume_yes:
        ask = confirmer or (lambda text: input(text).strip().lower() in {"y", "yes"})
        if not ask("Have you read them and done what they ask? Type yes: "):
            print("Not acknowledged.")
            return 1, load_state()
    with exclusive_lock():
        state = load_state()
        # Only posts that were shown and are still blocking now. A post that
        # arrived while the prompt was open was not shown, so it keeps blocking.
        shown = {item["id"] for item in items}
        acked_ids = {item["id"] for item in news.blocking_items(state)} & shown
        if not acked_ids:
            print("Those Arch news posts no longer need acknowledgement.")
            return (0 if not state.get("arch_news_blocking") else 1), state
        acked = list(dict.fromkeys([*(state.get("arch_news_acknowledged_ids") or []), *sorted(acked_ids)]))[-100:]
        state["arch_news_items"] = [
            {**item, "blocking": False, "acknowledged": True} if item.get("id") in acked_ids else item
            for item in state.get("arch_news_items") or []
        ]
        state["arch_news_blocking"] = any(item.get("blocking") for item in state["arch_news_items"])
        state["arch_news_acknowledged_ids"] = acked
        append_history({"event": "ack_news", "ids": sorted(acked_ids)})
        save_state(state)
        if state["arch_news_blocking"]:
            print("Acknowledged. Another Arch news post still needs reading before you can approve.")
        else:
            print("Acknowledged. You can approve the update now.")
        return 0, state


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
        print(f"Firmware updates stay a separate Omarchy step. Run: {FIRMWARE_COMMAND}")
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
    atomic.write_text(cancel_flag(), "1\n")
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
