"""Command-line interface for omarchy-safe-update."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from osu import __version__, backup, flow, snapshot
from osu.atomic import read_json
from osu.config import ConfigError, load
from osu.paths import config_file, status_file
from osu.state import load_state, public_status


def _cfg():
    try:
        return load()
    except ConfigError as exc:
        print(f"Config error: {exc}", file=sys.stderr)
        sys.exit(2)


def cmd_status(args: argparse.Namespace) -> int:
    state = load_state()
    status = public_status(state)
    if args.waybar:
        tooltip = status["detail"] or status["label"]
        payload = {
            "text": f"{status['label']}",
            "class": status["color"] if status["color"] in {"blue", "orange", "gray"} else "gray",
            "tooltip": tooltip,
            "alt": status["phase"],
        }
        print(json.dumps(payload))
        return 0
    if args.json:
        print(json.dumps(status, indent=2))
        return 0
    print(f"{status['label']} [{status['color']}]")
    if status.get("detail"):
        print(status["detail"])
    if status.get("waiting_for"):
        print("Waiting for: " + "; ".join(status["waiting_for"]))
    return 0


def cmd_tick(args: argparse.Namespace) -> int:
    flow.tick(_cfg(), dry_run=args.dry_run)
    return 0


def cmd_check(args: argparse.Namespace) -> int:
    state = flow.check_now(_cfg(), dry_run=args.dry_run)
    print(state.get("label"))
    print(state.get("detail"))
    return 0 if state.get("phase") != "failed" else 1


def cmd_approve(args: argparse.Namespace) -> int:
    state = flow.approve(_cfg(), assume_yes=args.yes, dry_run=args.dry_run)
    return 0 if state.get("phase") != "failed" else 1


def cmd_cancel(_args: argparse.Namespace) -> int:
    flow.cancel()
    return 0


def cmd_pause(args: argparse.Namespace) -> int:
    flow.pause(args.until or "")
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
        print(f"{mark:4} {item['name']}: {item['detail']}")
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
    if not path.is_file():
        print("No history yet.")
        return 0
    print(path.read_text(encoding="utf-8"), end="")
    return 0


def cmd_open(_args: argparse.Namespace) -> int:
    return flow.open_approval_terminal()


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="omarchy-safe-update",
        description="Check for Omarchy updates, wait for approval, then run omarchy update.",
    )
    parser.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    sub = parser.add_subparsers(dest="command", required=True)

    tick = sub.add_parser("tick", help="timer entry: check, download, notify")
    tick.add_argument("--dry-run", action="store_true")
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

    opener = sub.add_parser("open", help="open a terminal to approve")
    opener.set_defaults(func=cmd_open)
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    return int(args.func(args) or 0)


if __name__ == "__main__":
    sys.exit(main())
