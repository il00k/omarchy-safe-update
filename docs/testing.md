# Testing guide

## Automated tests

This project uses Python 3.11 or newer and the standard library only.

```bash
python3 -m unittest discover -s tests -v
shellcheck -x install.sh uninstall.sh bin/omarchy-safe-update helpers/omarchy-safe-update-download
```

Or:

```bash
make check
```

The tests:

- use a temporary home folder
- mock `checkupdates`, AUR, mise, and related commands
- mock `omarchy update` so nothing is installed
- cover config defaults, waits, restore, timers, install, uninstall, and the bar widget's QML properties
- include dry-run paths

CI also runs CodeQL, zizmor, actionlint, Semgrep, and dependency review.

## Dry run

```bash
omarchy-safe-update check --dry-run
omarchy-safe-update approve --dry-run
omarchy-safe-update tick --dry-run
```

Dry run still walks the flow, but it does not write a real backup or run the real update.

## Real-laptop manual checklist

Use a real Omarchy laptop. Do not run these steps as root.

1. Clone the repository and run `./install.sh` as your normal user.
2. Confirm `omarchy-safe-update status` says **Not checked yet** and the bar icon is a circle.
3. Run `omarchy-safe-update check`. Confirm the state matches reality: no updates, updates ready, or notices.
4. Confirm the bar shows an icon, not a sentence. Hover for the state in words.
5. Left-click the bar icon. Confirm the status popup opens and stays open until Close or Esc. It should list system and plugin updates by name, and offer Check now, Update / Approve, Settings, and Close.
6. Right-click, or run `omarchy-safe-update cancel`, and confirm nothing was installed.
7. If updates are waiting, run `omarchy-safe-update approve`, type `yes`, and type your password only in Omarchy's prompt.
8. Confirm `omarchy update -y` ran, not a private pacman install, and that Omarchy did not ask a second time.
9. Confirm health checks ran and the bar returned to gray if they passed.
10. Run `omarchy-safe-update rollback` and confirm it prints Limine and systemd-boot snapshot steps, the snapshot number Omarchy took, and a config backup path.
11. Unplug power if this is a laptop. Run a scheduled-style wait by approving or waiting for the timer, and confirm it waits on battery.
12. Run `omarchy-safe-update pause 1d`, then `check`, and confirm the pause stays in place. Then `resume`.
13. Edit the schedule, run `omarchy-safe-update timer apply`, and confirm `systemctl --user list-timers` shows the Safe Update timers.
14. Run `./uninstall.sh`. Confirm the bar icon and timers are gone, and that config and history were kept.
15. If you installed the optional helper, confirm uninstall either removed it or printed the exact `sudo rm` command.

Record anything that did not match this list in a bug report. Do not include passwords or secrets.
