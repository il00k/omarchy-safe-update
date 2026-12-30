# Bar icon

On current Omarchy, the installer adds a **Safe Update** bar widget. By default the label is shown, so you do not have to rely on color.

The default palette follows your Omarchy theme. If you want the colorblind-safe palette, set `accessibility.color_palette = "colorblind-safe"`. That palette uses blue, orange, and gray. Red and green are not used in that palette.

| State | Colorblind-safe color | Shape | Meaning |
| --- | --- | --- | --- |
| Ready | Blue `#2F80ED` | ▲ | Updates are ready, and nothing urgent is blocking them. |
| Attention | Orange `#E8833A` | ■ | Something needs attention: waiting, installing, a failed check, a riskier update, or a security review. |
| Idle | Gray `#8A8F98` | ● | Idle, paused, checking, or not checked yet. |

Shapes are on by default. You can turn labels, shapes, high contrast, larger text, and reduced motion on or off in `[accessibility]`. See [Configuration](configuration.md).

Larger text uses the bar button's own text size. High contrast draws the label in bold, because the current Omarchy bar button does not expose a font weight.

## Labels you may see

| Label | Usual state | Meaning |
| --- | --- | --- |
| Not checked yet | Idle | No check has run. |
| Checking | Idle | A check is running now. |
| No updates | Idle | This computer is up to date, or the last update finished cleanly. |
| No system updates | Idle | Firmware, plugins, or themes may have notices, but nothing is queued to install. |
| Updates ready | Ready, or attention if the update looks riskier | Packages or other enabled categories are waiting for you. |
| Notices | Idle | Only notify-only items are waiting. |
| Waiting | Attention | A wait-while condition is holding a check or an approved install. |
| Preparing | Attention | Backup and snapshot checks are running. You can still cancel. |
| Installing | Attention | Omarchy's own update is running. Type your password in that window. |
| Checking health | Attention | Health checks are running after the update. |
| Paused | Idle | Checks and installs are paused. |
| Check failed | Attention | A check tool could not run. |
| Stopped | Attention | Snapshot support or the config backup was missing, so install did not start. |
| Failed | Attention | `omarchy update` did not finish cleanly. |
| Needs attention | Attention | Health checks failed after the update. Rollback is available. |

Hover the icon to read the detail line.

## Clicks

| Click | What it does |
| --- | --- |
| Left click | Opens a terminal so you can approve. |
| Right click | Cancels if installation has not started. |
| Middle click | Checks for updates now. |

## Waybar

If you still use Waybar, add the snippet from `~/.local/share/omarchy-safe-update/waybar/module.jsonc` and the colors from `waybar/style.css`. The same clicks apply: left opens approval, right cancels, middle checks now.

With the default theme palette, Waybar keeps the bar's own text color. With `colorblind-safe`, the stylesheet applies blue, orange, and gray.

## Status from a terminal

```bash
omarchy-safe-update status
omarchy-safe-update status --json
omarchy-safe-update status --waybar
```
