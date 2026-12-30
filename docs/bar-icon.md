# Bar icon

On current Omarchy, the installer adds a **Safe Update** icon to the bar. The bar shows the icon only. The state in words is in the tooltip and in the status window.

## Shapes

Color is not the only cue. Each state has its own shape.

| State | Shape | Meaning |
| --- | --- | --- |
| Up to date | ● | Idle, paused, checking, notices only, or not checked yet. |
| Updates available | ▲ | Updates are ready to approve. |
| Retry pending | ◆ | A check or install is waiting, and it will be tried again. |
| Error | ■ | A check failed, an install failed, or health checks need attention. |

The icon uses the theme's normal foreground color, the same token the other bar icons use. It does not use the muted color.

Turn on `accessibility.color_palette = "colorblind-safe"` if you also want blue, orange, and gray accents. The shapes stay the same.

## Status window

Left-click the icon to open the status window. It stays open until you choose **Close**, or until you click outside it.

The window shows:

- the current state in words
- pending system updates
- pending plugin updates
- **Check now**
- **Update / Approve**, with a confirm step
- **Settings**: notify-only on or off, the schedule, and the accessibility toggles
- **Close**

Approving does not skip Omarchy's own update. After you confirm, a terminal opens and runs the approval path, which calls `omarchy update`. Type your password there if Omarchy asks.

## Clicks

| Click | What it does |
| --- | --- |
| Left click | Opens or closes the status window. |
| Right click | Cancels if installation has not started. |
| Middle click | Checks for updates now. |

Hover the icon to read the state in words.

## Waybar

If you still use Waybar, add the snippet from `~/.local/share/omarchy-safe-update/waybar/module.jsonc` and the colors from `waybar/style.css`. Left click opens the status window. Right click cancels. Middle click checks now.

With the default theme palette, Waybar keeps the bar's own text color. With `colorblind-safe`, the stylesheet applies blue, orange, and gray.

## Status from a terminal

```bash
omarchy-safe-update status
omarchy-safe-update status --json
omarchy-safe-update status --waybar
omarchy-safe-update window
```
