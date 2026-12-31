# Bar icon

On current Omarchy, the installer adds a **Safe Update** icon to the bar. The bar shows the icon only. The state in words is in the tooltip and in the status window.

## Shapes

Color is not the only cue. Each state has its own shape.

| State | Shape | Meaning |
| --- | --- | --- |
| Up to date | ● | Idle, paused, checking, notices only, or not checked yet. |
| Updates available | ▲ | Updates are ready to approve. |
| Retry pending / Warnings | ◆ | A check or install is waiting to retry, or the last update finished with warnings. |
| Error | ■ | A check failed, a package conflict or interrupted update needs attention, an install failed, or health checks failed. |

The icon uses the theme's normal foreground color, the same token the other bar icons use. It does not use the muted color.

Turn on `accessibility.color_palette = "colorblind-safe"` if you also want blue, orange, and gray accents. The shapes stay the same.

## Status window

Left-click the icon to open the status window in the center of the screen. Drag the title bar to move it. It stays open until you choose **Close** or **Quit**, or press Esc. It does not need Tk or any other extra package.

Opening **Settings** grows the window downward and keeps the top edge where you left it. The window moves up only when the bottom would leave the screen, and it stays below the bar.

The installer writes `~/.config/hypr/omarchy-safe-update.lua` so that window can float and open centered. The rule matches class `org.quickshell` and title `Omarchy Safe Update`. It does not edit `hyprland.lua`, because `omarchy-refresh-hyprland` overwrites that file. Add `require("hypr.omarchy-safe-update")` to `~/.config/hypr/hyprland.lua` yourself, and again after a refresh. The uninstaller removes the rule file and that require line when they belong to this app.

The window shows:

- a status line: Recovery needed, Action needed (blocking Arch news or a blocked pre-flight check), Post-update health failed, Finished with warnings, Health passed, Package conflict, Check failed, Checking, Retry pending, Updates available, Plugin updates available, Theme updates available, or Up to date, in that priority order, with the matching icon and a prominent **Reboot required** badge when kernel, microcode, firmware, or core system updates require a restart
- the last check time in local time, such as Today 2:46 PM
- **Interrupted-update recovery** card when an update stopped mid-way or left a pacman lock behind, showing live vs. stale lock status and `omarchy-safe-update recover` guidance (never auto-deleting `/var/lib/pacman/db.lck`)
- **Arch news gate** cards: unread manual-intervention posts with title, date, summary, and **Acknowledge news** (`omarchy-safe-update ack-news`), a subtle confirmation row once acknowledged, or an offline warning banner when the feed cannot be reached
- **Pre-flight checks** summary: compact pass chips (power, disk space, Omarchy update lock, pacman lock) and whether **Omarchy will snapshot first** (or a warning badge and setup steps when Snapper is not configured), or a clear list of failing/blocked checks with actionable reasons
- **Post-update health** summary: passed check chips, any update warnings (such as mise/AUR issues or an unconfirmed snapshot), and `.pacnew` count, or failed units and URL/port/service check details with rollback guidance for both Limine (`omarchy snapshot restore`) and systemd-boot (`omarchy snapshot boot <N>` and `omarchy snapshot restore <N>`)
- pending system and AUR updates with `old → new` versions, risk flags (kernel, GPU driver, init system, package manager, bootloader, etc.), and a **Reboot required** badge
- pending plugin updates, by plugin name
- pending theme updates, by theme name, when any are waiting
- clean empty (up to date / not checked yet), check/status error (including package conflicts), and loading states that respect `reduced_motion`
- **Check**
- **Update / Approve**, with a confirm step. It stays off, with a one-line reason under it, while recovery is needed, blocking Arch news is unacknowledged, a pre-flight check blocks, the last update's health checks failed, a package conflict needs an interactive `omarchy update`, the last check failed, status is unavailable, or a check is running
- **Settings**: one mode choice among Notify only, Approve, and Download, plus the schedule time and the accessibility toggles (all defaulting to off on a fresh install)
- **Help** opens an in-panel guide. It explains the modes, safety gates and recovery, bar shapes, approval, accessibility, and where the config and logs live. **Back** returns to the status view.
- The left side holds Check, Update / Approve, Settings, Help, Close, and Quit. The right side shows real check, download, or install progress while something is running. When nothing is running, it shows the safety-gate summaries and pending updates. Notify only shows **Not downloading**.
- **Quit** and **Close**

A failed settings save is shown in the popup. The schedule buttons move the check by one hour or 15 minutes and keep any weekday or other calendar constraint already in the schedule.

Approving does not skip Omarchy's own update. After you confirm, a terminal opens and runs the approval path, which calls `omarchy update -y`. Your confirmation is the only approval; Omarchy does not ask again. Omarchy takes its own pre-update Snapper snapshot first (Safe Update does not take a snapshot itself). Type your password there if Omarchy's sudo prompt asks. Firmware is never installed by Safe Update; run `omarchy-update-firmware` yourself when firmware is waiting.

## Clicks

| Click | What it does |
| --- | --- |
| Left click | Opens or closes the status popup. |
| Right click | Cancels if installation has not started. |
| Middle click | Checks for updates now. |

Hover the icon to read the state in words.

## Status from a terminal

```bash
omarchy-safe-update status
omarchy-safe-update status --json
omarchy-safe-update window
```

`omarchy-safe-update window` opens the bar popup when the Omarchy shell confirms that the Safe Update widget answered. If the shell is not available, or the widget does not answer, it opens a terminal menu instead. That menu lists system and plugin names, can change settings, and Quit exits without waiting for a key press.
