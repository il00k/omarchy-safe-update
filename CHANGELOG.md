# Changelog

## 0.1.0 — unreleased

First version of Omarchy Safe Update.

- User-level installer, timers, and bar status. Notify-only by default.
- Checks for system, AUR, mise, Flatpak, Snap, firmware, plugins, and themes.
- Installs only after approval, through Omarchy's own `omarchy update`.
- Wait-while conditions, quiet hours, `~/.config` backup, health checks, and rollback guidance.
- Optional argument-less download helper with a private scratch database.
- The OmaKeel hook module stays in the repo for a later tie-in. v1 does not call it, and there is no config key that turns it on.
- Profiles for a single laptop, developer, gamer, and multi-machine note.
- Documentation in `docs/`, plus security, contributing, and repository templates.
- Firmware stays a separate Omarchy step. Metered checks accept ordinary `nmcli` output. Cancel, pause, category updates, and config restore fail closed instead of reporting a false success.
- Accessibility look settings are optional and all off on a fresh install, so the default look follows the Omarchy theme. Colorblind-safe blue/orange/gray, labels, shapes, contrast, larger text, plain notifications, and reduced motion can be turned on. Status always shows a shape and words, so it never relies on color alone.
- The bar widget uses WidgetButton properties that current Omarchy actually exposes. Larger text sets `fontSize`, and high contrast draws a bold label beside the button.
- The installer rescans the Omarchy plugin registry, retries enable, and reports a widget enable failure instead of hiding it.
- The retry timer starts only while a check or install is waiting to be tried again.
- The installer adds a user-level app menu entry with its own icon. It opens a terminal status view with check, update now, and settings. The uninstaller removes that entry.
- The bar widget imports Omarchy theme colors with the Commons namespace, so the status text stays readable. The app menu name is Safe Update, in the System category only.
- Plugin and theme notices use singular and plural wording, such as "2 plugin updates are available and stay notify-only."
- A stopped install clears a pending retry. An expired pause can resume retries. Disabling timers stays in effect until timers are applied again. The desktop entry quotes its command and does not write through a symlink.
- The bar shows an icon with a distinct shape for each state. Clicking it opens a status popup that stays open until Close or Esc. The popup lists pending system and plugin updates by name and can check, approve, and change settings. It does not need Tk.
- The bar widget uses Quickshell `IpcHandler`, not `ShellIpc`, so it can load on current Omarchy releases. Settings saves queue overlapping clicks, keep custom schedule constraints, and restore timer units if applying a new schedule fails.
- Queued settings saves start again after the previous save process has fully stopped, including when the command fails to start.
- A settings save keeps the real exit code even if the process reports that it has stopped before the exit signal arrives.
- The popup action buttons wrap so Close stays inside the popup, including with larger text. Mode is one choice among Notify only, Approve, and Download.
- The status view is a centered floating window. Drag the title to move it. The installer adds a Hyprland rule for that window, and the uninstaller removes the rule.
- The Hyprland rule is added through a symlinked config, unowned rule files are left alone, and uninstall leaves the config intact if the end marker is missing.
- The status window has a clearer header, larger text, update cards, and a pinned button bar. Plugin updates show as updates available, and the last check time uses the local clock.
- Opening Settings grows the status window downward and keeps the top edge in place. The window moves up only when the bottom would leave the screen, and it stays below the bar.
- The status window has a Help view. Help opens it, and Back returns to the status view.
- The status window uses a left button column and a right progress pane. Progress comes from check steps and from pacman or Omarchy output. Notify only shows Not downloading.
- Help keeps the top edge in place, scrolls when it does not fit, and Back restores the previous position. A Check lists the real check steps and says Checking until it finishes. The update terminal restores its original mode after a stdin read error. Uninstall tries to remove the optional helper and sudoers file.
- Help restore waits until the window has actually moved, and closing the window does not reuse the previous Help position. Checking stays visible until the check command finishes and the following status refresh returns.
- A Help resize retry keeps the first saved top edge. Closing and reopening the window ignores a fit that belonged to the previous open.
- Help ignores a saved position from an earlier window session. A failed fit-session write is retried and does not count as a successful resize.
- A resize keeps the window on screen. The top edge moves only when the current position would leave the window under the bar or off screen. A retry restores the saved top-left even if the size changed, and a stale fit does not clear a newer origin.
- Safety gates fail closed. Omarchy's own snapshot attempt no longer replaces this app's snapshot; only an active, unmasked snap-pac `PreTransaction` hook does. Background timers never start an install or ask sudo for a password; they notify when an approved update is ready. The download helper path is fixed, sudo is called by absolute path, and no environment variable can switch off or redirect a safety gate.
- An unknown `pgrep` result never reports the pacman lock as stale, and the manual removal step is quoted. Arch news text is stripped of terminal control and bidi characters, links must be https, redirects are checked before they are followed, and the feed must be UTF-8. A news feed that cannot be read is shown as a warning before you type yes.
- Failed-unit health checks fail when systemctl cannot answer. Health URL redirects are validated. `schedule.randomized_delay` accepts only a plain time span. History, cancel, progress, timer-flag, and backup writes are atomic and refuse symlinks, and config restore skips links, devices, and FIFOs.
- The status window now displays every v1.1 safety gate and state: Arch news gate (blocking posts with title, date, summary, and Acknowledge news action; acknowledged confirmation row; offline warning banner), pre-flight pass/blocked summary with snapshot readiness, pending updates with `old → new` versions, risk flags, and a prominent **Reboot required** badge, post-update health pass/fail details (including failed units, URL/port checks, `.pacnew` notices, and Snapper/Limine rollback pointers), interrupted-update recovery with live vs. stale pacman lock status (never auto-deleting `db.lck`), and polished empty, error, and loading states.
- Fixed the QML fallback and plugin manifest default for `distinct_shapes` / `distinctShapes` to `false` so every accessibility option starts off on a fresh install while keeping icon + text indicators across both theme and colorblind-safe modes.
- `omarchy-safe-update ack-news --id <post_id>` (repeatable) acknowledges only the named Arch news posts. Any other blocking post, including one that arrives after you read the first or while the prompt is open, still blocks approve. An empty or unknown-only id list acknowledges nothing.
- Snapshot detection only trusts a snap-pac hook whose Exec program is `snap-pac` itself with `pre` as its first argument, rejects triggers with negated targets, and reads `HookDir` from `pacman.conf` in pacman's override order. The cancel flag is re-checked right before the install phase on every snapshot path, and `pgrep` is called by absolute path.
- Update check commands are module constants, never environment overrides. The timer refuses an executable path with whitespace, quotes, backslashes, `%` specifiers, or a leading ExecStart prefix. Every Arch news post in the lookback window is evaluated, not only the newest ten, and feed links are checked as sent.
- Approve and menu output, history output, and health check names are stripped of terminal control and bidi characters. Ports refuse booleans, URLs refuse any userinfo, and `history` refuses a symlinked or non-regular file.
- The status window's **Acknowledge news** passes the exact blocking post ids it shows (`ack-news --yes --id …`), resets its confirm step when the set of blocking posts changes, and refuses ids that are empty, too long, start with `-`, or carry control characters. When the news gate blocks but no post details loaded, it shows an **Open archlinux.org/news** fallback instead of a fake count and does not let you acknowledge unseen posts. Links open only for `https://archlinux.org/` and `https://www.archlinux.org/` pages. A live pacman lock reads "live or unknown — do not remove".
- **Update / Approve** is off, with a one-line reason under it, while recovery is needed, Arch news is unacknowledged, a pre-flight check blocks, the last update's health checks failed, the last check failed, status is unavailable, or a check is running. The headline puts recovery, then "Action needed", then the post-update health result ahead of check errors and routine states. Pre-flight counts blocked and warning rows separately and agrees with the rows. Health failures list each unit once and give numbered rollback steps with each command on its own monospace line, and health results list up to three `.pacnew`/`.pacsave` paths with `pacdiff` guidance. Pending rows show a risk chip on every row (such as "High · kernel" or a quiet "Low"), and long versions elide. Stale cards dim and Check is off while a check runs. The window uses only glyphs the Omarchy fonts carry.
