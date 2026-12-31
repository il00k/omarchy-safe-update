"""Command-line interface for omarchy-safe-update."""

from __future__ import annotations

import argparse
import json
import os
import stat
import sys
from pathlib import Path

from osu import __version__, backup, flow, helper, snapshot, timer
from osu.config import ConfigError, load
from osu.news import safe_text
from osu.paths import config_file
from osu.state import load_state, lock_held, public_status

MAX_HISTORY_BYTES = 4 * 1024 * 1024


def _cfg():
    try:
        return load()
    except ConfigError as exc:
        print(f"Config error: {exc}", file=sys.stderr)
        sys.exit(2)


def cmd_status(args: argparse.Namespace) -> int:
    from osu.accessibility import bar_text, settings, tone_for

    from osu import recovery

    state = load_state()
    status = public_status(state)
    # Read-only: status never writes state, so look again for leftovers now.
    status["recovery"] = recovery.detect(state, update_running=lock_held())
    try:
        look = settings(load())
    except Exception:
        look = settings({})
    status["accessibility"] = look
    status["tone"] = tone_for(status["color"])
    status["bar_text"] = bar_text(status["label"], status["color"], look)
    try:
        cfg = load()
        status["mode"] = cfg["mode"]
        status["schedule"] = cfg["schedule"]["on_calendar"]
    except Exception:
        status["mode"] = "notify"
        status["schedule"] = ""
    from osu.accessibility import icon_glyph, icon_state

    status["icon"] = icon_state(status)
    status["glyph"] = icon_glyph(status)
    from osu.progress import load_progress

    status["progress"] = load_progress(mode=str(status.get("mode") or "notify"))
    if args.waybar:
        classes = [status["color"] if status["color"] in {"blue", "orange", "gray"} else "gray"]
        classes.append(look["color_palette"])
        if look["high_contrast"]:
            classes.append("high-contrast")
        if look["large_text"]:
            classes.append("large-text")
        payload = {
            "text": status["bar_text"],
            "class": " ".join(classes),
            "tooltip": status["detail"] or status["label"],
            "alt": status["phase"],
        }
        print(json.dumps(payload))
        return 0
    if args.json:
        print(json.dumps(status, indent=2))
        return 0
    print(f"{safe_text(status['label'])} [{safe_text(status['color'])}]")
    if status.get("detail"):
        print(safe_text(status["detail"]))
    if status.get("waiting_for"):
        print("Waiting for: " + "; ".join(safe_text(item) for item in status["waiting_for"]))
    if status["recovery"]["detected"]:
        print(safe_text(status["recovery"]["summary"]))
        for step in status["recovery"]["steps"]:
            print(f"  {safe_text(step)}")
    return 0


def cmd_tick(args: argparse.Namespace) -> int:
    flow.tick(_cfg(), dry_run=args.dry_run, scheduled=args.scheduled, retry=args.retry)
    return 0


def cmd_check(args: argparse.Namespace) -> int:
    state = flow.check_now(_cfg(), dry_run=args.dry_run)
    print(safe_text(state.get("label")))
    print(safe_text(state.get("detail")))
    return 0 if state.get("phase") != "failed" else 1


def cmd_approve(args: argparse.Namespace) -> int:
    state = flow.approve(_cfg(), assume_yes=args.yes, dry_run=args.dry_run)
    return 0 if state.get("phase") != "failed" else 1


def cmd_recover(_args: argparse.Namespace) -> int:
    code, _state = flow.recover()
    return code


def cmd_ack_news(args: argparse.Namespace) -> int:
    code, _state = flow.acknowledge_news(assume_yes=args.yes, ids=args.ids)
    return code


def cmd_cancel(_args: argparse.Namespace) -> int:
    flow.cancel()
    return 0


def cmd_pause(args: argparse.Namespace) -> int:
    state = flow.pause(args.until or "")
    if not state.get("pause_ok"):
        return 1
    print("Updates paused.")
    return 0


def cmd_resume(_args: argparse.Namespace) -> int:
    flow.resume()
    print("Updates resumed.")
    return 0


def cmd_health(_args: argparse.Namespace) -> int:
    from osu import health

    results = health.run_checks(_cfg())
    failed = 0
    for item in results:
        mark = "ok" if item.get("ok") else "FAIL"
        print(f"{mark:4} {safe_text(item['name'])}: {safe_text(item['detail'])}")
        if not item.get("ok"):
            failed += 1
    return 1 if failed else 0


def cmd_rollback(_args: argparse.Namespace) -> int:
    print(snapshot.rollback_instructions())
    latest = backup.latest_backup()
    if latest:
        print(f"Latest ~/.config backup: {latest}")
    else:
        print("No ~/.config backup is stored yet.")
    return 0


def cmd_restore_config(args: argparse.Namespace) -> int:
    archive = Path(args.archive) if args.archive else backup.latest_backup()
    if archive is None:
        print("No backup found.")
        return 1
    print(f"This will restore ~/.config from {archive}")
    if not args.yes:
        answer = input("Type yes to restore: ").strip().lower()
        if answer not in {"y", "yes"}:
            print("Cancelled.")
            return 1
    backup.restore_config(archive)
    print("Restored ~/.config from the backup.")
    return 0


def cmd_history(_args: argparse.Namespace) -> int:
    from osu.paths import history_file

    path = history_file()
    if path.is_symlink():
        print(f"Refusing to read history through a symlink: {path}", file=sys.stderr)
        return 1
    try:
        # O_NOFOLLOW closes the gap between the symlink check and the open.
        fd = os.open(path, os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0))
    except FileNotFoundError:
        print("No history yet.")
        return 0
    except OSError as exc:
        print(f"Could not read history: {exc.strerror or exc}", file=sys.stderr)
        return 1
    with os.fdopen(fd, "rb") as handle:
        if not stat.S_ISREG(os.fstat(handle.fileno()).st_mode):
            print(f"Refusing to read history that is not a regular file: {path}", file=sys.stderr)
            return 1
        data = handle.read(MAX_HISTORY_BYTES + 1)
    text = data[:MAX_HISTORY_BYTES].decode("utf-8", "replace")
    print("\n".join(safe_text(line) for line in text.splitlines()))
    if len(data) > MAX_HISTORY_BYTES:
        print(f"... history is longer than {MAX_HISTORY_BYTES // (1024 * 1024)} MiB; the rest is not shown.")
    return 0


def cmd_open(_args: argparse.Namespace) -> int:
    from osu.launch import open_window

    return open_window()


def cmd_window(_args: argparse.Namespace) -> int:
    from osu.launch import open_window

    return open_window()


def cmd_approve_terminal(_args: argparse.Namespace) -> int:
    from osu.launch import installed_command, open_terminal

    return open_terminal([installed_command(), "approve", "--yes"])


def cmd_timer(args: argparse.Namespace) -> int:
    cfg = _cfg()
    try:
        if args.timer_action == "apply":
            ok, detail = timer.apply_schedule(cfg, enable=not args.no_enable)
            print(detail)
            return 0 if ok else 1
        if args.timer_action == "status":
            for name, path in timer.unit_paths().items():
                owned = "ours" if timer.is_managed(path) else ("foreign" if path.exists() else "missing")
                print(f"{name}: {owned} ({path})")
            return 0
        if args.timer_action == "disable":
            timer.disable_timers()
            print("Timers disabled.")
            return 0
    except FileExistsError as exc:
        print(str(exc), file=sys.stderr)
        return 1
    except TimeoutError as exc:
        print(str(exc), file=sys.stderr)
        return 1
    return 1


def cmd_helper(args: argparse.Namespace) -> int:
    if args.helper_action == "status":
        installed = helper.trusted_helper() is not None
        print("Download helper is installed." if installed else "Download helper is not installed.")
        return 0
    if args.helper_action == "print-sudoers":
        print(helper.print_sudoers(), end="")
        print("# Optional. Review with visudo. Never grant NOPASSWD for omarchy update.")
        return 0
    if args.helper_action == "install":
        source = Path(__file__).resolve().parents[2] / "helpers" / "omarchy-safe-update-download"
        if not source.is_file():
            source = Path(__file__).resolve().parents[1] / "helpers" / "omarchy-safe-update-download"
        data_source = Path.home() / ".local/share/omarchy-safe-update/helpers/omarchy-safe-update-download"
        if data_source.is_file():
            source = data_source
        return helper.install_helper(source, assume_yes=args.yes)
    if args.helper_action == "uninstall":
        ok, detail = helper.uninstall_helper()
        print(detail)
        return 0 if ok else 1
    return 1


def cmd_menu(args: argparse.Namespace) -> int:
    from osu.menu import run_menu

    return run_menu(from_desktop=args.from_desktop)


def cmd_config(args: argparse.Namespace) -> int:
    if args.config_action == "set":
        from osu.config import ConfigError, set_value

        if not args.key or args.value is None:
            print("Usage: omarchy-safe-update config set <key> <value>", file=sys.stderr)
            return 2
        try:
            set_value(args.key, args.value)
        except (ConfigError, ValueError, FileExistsError, TimeoutError) as exc:
            print(f"Config error: {exc}", file=sys.stderr)
            return 2
        print(f"Saved {args.key}.")
        return 0
    cfg = _cfg()
    if args.config_action == "show":
        print(f"mode = {cfg['mode']}")
        print(f"schedule.on_calendar = {cfg['schedule']['on_calendar']}")
        access = cfg["accessibility"]
        print(f"accessibility.color_palette = {access['color_palette']}")
        print(f"accessibility.status_text_labels = {str(access['status_text_labels']).lower()}")
        print(f"accessibility.high_contrast = {str(access['high_contrast']).lower()}")
        print(f"accessibility.distinct_shapes = {str(access['distinct_shapes']).lower()}")
        print(f"accessibility.large_text = {str(access['large_text']).lower()}")
        print(f"accessibility.plain_notifications = {str(access['plain_notifications']).lower()}")
        print(f"accessibility.reduced_motion = {str(access['reduced_motion']).lower()}")
        print(f"config file: {config_file()}")
        return 0
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="omarchy-safe-update",
        description="Check for Omarchy updates, wait for approval, then run omarchy update.",
    )
    parser.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    sub = parser.add_subparsers(dest="command", required=True)

    tick = sub.add_parser("tick", help="timer entry: check, optional download, notify")
    tick.add_argument("--dry-run", action="store_true")
    tick.add_argument("--scheduled", action="store_true")
    tick.add_argument("--retry", action="store_true")
    tick.set_defaults(func=cmd_tick)

    check = sub.add_parser("check", help="check for updates now")
    check.add_argument("--dry-run", action="store_true")
    check.set_defaults(func=cmd_check)

    status = sub.add_parser("status", help="show current status")
    status.add_argument("--json", action="store_true")
    status.add_argument("--waybar", action="store_true")
    status.set_defaults(func=cmd_status)

    approve = sub.add_parser("approve", help="approve and start the update")
    approve.add_argument("--yes", action="store_true", help="skip the typed confirmation")
    approve.add_argument("--dry-run", action="store_true")
    approve.set_defaults(func=cmd_approve)

    recover = sub.add_parser("recover", help="explain and reset an interrupted update")
    recover.set_defaults(func=cmd_recover)

    ack_news = sub.add_parser("ack-news", help="acknowledge Arch news that needs manual intervention")
    ack_news.add_argument("--yes", action="store_true", help="skip the typed confirmation")
    ack_news.add_argument(
        "--id",
        dest="ids",
        action="append",
        metavar="POST_ID",
        help="acknowledge only this post (repeatable); other blocking posts keep blocking",
    )
    ack_news.set_defaults(func=cmd_ack_news)

    cancel = sub.add_parser("cancel", help="cancel before installation starts")
    cancel.set_defaults(func=cmd_cancel)

    pause = sub.add_parser("pause", help="pause checks and installs")
    pause.add_argument("until", nargs="?", default="", help="1d, 1w, or empty until resume")
    pause.set_defaults(func=cmd_pause)

    resume = sub.add_parser("resume", help="resume after a pause")
    resume.set_defaults(func=cmd_resume)

    health = sub.add_parser("health", help="run health checks now")
    health.set_defaults(func=cmd_health)

    rollback = sub.add_parser("rollback", help="show how to roll back")
    rollback.set_defaults(func=cmd_rollback)

    restore = sub.add_parser("restore-config", help="restore ~/.config from a backup")
    restore.add_argument("archive", nargs="?")
    restore.add_argument("--yes", action="store_true")
    restore.set_defaults(func=cmd_restore_config)

    history = sub.add_parser("history", help="show recent history")
    history.set_defaults(func=cmd_history)

    opener = sub.add_parser("open", help="open the status window")
    opener.set_defaults(func=cmd_open)

    window = sub.add_parser("window", help="open the status window")
    window.set_defaults(func=cmd_window)

    approve_term = sub.add_parser("approve-terminal", help="open a terminal to run an approved update")
    approve_term.set_defaults(func=cmd_approve_terminal)

    menu = sub.add_parser("menu", help="show status and offer check, update, and settings")
    menu.add_argument("--from-desktop", action="store_true", help="open a terminal when launched from the app menu")
    menu.set_defaults(func=cmd_menu)

    timer_parser = sub.add_parser("timer", help="write or inspect systemd user timers")
    timer_parser.add_argument("timer_action", choices=["apply", "status", "disable"])
    timer_parser.add_argument("--no-enable", action="store_true")
    timer_parser.set_defaults(func=cmd_timer)

    helper_parser = sub.add_parser("helper", help="optional download helper")
    helper_parser.add_argument("helper_action", choices=["status", "install", "uninstall", "print-sudoers"])
    helper_parser.add_argument("--yes", action="store_true")
    helper_parser.set_defaults(func=cmd_helper)

    config_parser = sub.add_parser("config", help="show or change config")
    config_parser.add_argument("config_action", choices=["show", "set"])
    config_parser.add_argument("key", nargs="?")
    config_parser.add_argument("value", nargs="?")
    config_parser.set_defaults(func=cmd_config)
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    return int(args.func(args) or 0)


if __name__ == "__main__":
    sys.exit(main())
