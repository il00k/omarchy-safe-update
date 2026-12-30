# Bar icon

On current Omarchy, the installer adds a **Safe Update** bar widget. The label is always shown, so you do not have to rely on color. The colors are blue, orange, and gray. Red and green are not used.

| Color | Hex | Meaning |
| --- | --- | --- |
| Blue | `#2F80ED` | Updates are ready, and nothing urgent is blocking them. |
| Orange | `#E8833A` | Something needs attention: waiting, installing, a failed check, a riskier update, or a security review. |
| Gray | `#8A8F98` | Idle, paused, checking, or not checked yet. |

## Labels you may see

| Label | Usual color | Meaning |
| --- | --- | --- |
| Not checked yet | Gray | No check has run. |
| Checking | Gray | A check is running now. |
| No updates | Gray | This computer is up to date, or the last update finished cleanly. |
| No system updates | Gray | Firmware, plugins, or themes may have notices, but nothing is queued to install. |
| Updates ready | Blue, or orange if the update looks riskier | Packages or other enabled categories are waiting for you. |
| Notices | Gray | Only notify-only items are waiting. |
| Waiting | Orange | A wait-while condition is holding a check or an approved install. |
| Preparing | Orange | Backup and snapshot checks are running. You can still cancel. |
| Installing | Orange | Omarchy's own update is running. Type your password in that window. |
| Checking health | Orange | Health checks are running after the update. |
| Paused | Gray | Checks and installs are paused. |
| Check failed | Orange | A check tool could not run. |
| Stopped | Orange | Snapshot support or the config backup was missing, so install did not start. |
| Review security | Orange | OmaKeel found urgent findings. Review them, then approve again. |
| Failed | Orange | `omarchy update` did not finish cleanly. |
| Needs attention | Orange | Health checks failed after the update. Rollback is available. |

Hover the icon to read the detail line.

## Clicks

| Click | What it does |
| --- | --- |
| Left click | Opens a terminal so you can approve. |
| Right click | Cancels if installation has not started. |
| Middle click | Checks for updates now. |

## Waybar

If you still use Waybar, add the snippet from `~/.local/share/omarchy-safe-update/waybar/module.jsonc` and the colors from `waybar/style.css`. The same clicks apply: left opens approval, right cancels, middle checks now.

## Status from a terminal

```bash
omarchy-safe-update status
omarchy-safe-update status --json
omarchy-safe-update status --waybar
```
