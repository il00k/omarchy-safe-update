# Wait-while conditions and health checks

The updater tries not to interrupt you, and it checks that the computer still works after an update.

## When waits apply

Waits apply to:

- a scheduled background check
- a retry after a blocked check
- an install after you approve

A manual `omarchy-safe-update check` still looks for updates even if a wait would block a scheduled check. A pause still blocks a manual check.

If `wait.enabled` is `false`, battery, metered, fullscreen, idle, and process waits are skipped. Free disk space is still checked.

## Wait-while conditions

| Condition | Default | What happens |
| --- | --- | --- |
| Free disk space | wait under 10 GB | Always checked. |
| On battery | on | Waits while the laptop is discharging. A desktop on mains power does not wait. If battery status cannot be read, it waits. |
| Minimum battery percent | `0` | `0` means wait whenever on battery. A higher number waits only below that percent. |
| Metered network | on | Waits on a metered network. Ordinary `nmcli` values such as `no (guessed)` count as unmetered. Loopback `unknown` lines are ignored when another device reports yes or no. If no device reports a clear yes or no, it waits. |
| Fullscreen app | on | Waits while Hyprland reports a fullscreen window. |
| Idle time | `0` (off) | If you set minutes, waits until the computer has been idle that long. |
| Process list | empty | Waits while any listed process name is running. |

When a wait is active, the bar turns orange and the label says **Waiting**. The detail line lists the reasons. The retry timer starts only then, and it stops again when nothing is waiting. A normal notify-only check does not keep a retry timer running. A timer never installs: when an approved update stops waiting, it notifies you and sets the status to **Ready to install**, and you approve again in the approval terminal.

## Health checks

Health checks run after `omarchy update` finishes. They also run when it exits with an error after packages had already changed (for example a boot-file check that failed, or an interrupted run), so a half-finished update is never reported as "nothing was installed". You can also run them yourself:

```bash
omarchy-safe-update health
```

Built-in checks, all on by default:

- **network** — look up an internet address, or ping `1.1.1.1`
- **display** — Hyprland reports a monitor, or a display session is present
- **shell** — Omarchy shell or Quickshell is running

These checks only read status. They never stop or restart a service.

## Restart needed

After an update, status says **Restart to finish the update** when any of the checks Omarchy's `omarchy-update-restart` uses is true:

- the running kernel's `/usr/lib/modules/<uname -r>/modules.builtin` is gone or no package owns it (`pacman -Qo`), so the running kernel was upgraded or removed
- Omarchy left `~/.local/state/omarchy/reboot-required`
- a running Hyprland's binary was replaced on disk (`/proc/<pid>/exe` ends in `(deleted)`)

It also says so when this update changed microcode, firmware, or core libraries. When Omarchy could not verify the boot files, no restart is suggested at all: like `omarchy update`, this app says not to reboot until `omarchy update` completes. Omarchy's update runs with `-y`, so it prints a "reboot later" note instead of asking to reboot, and this app's health checks always get to run first.

Failed checks are retried for `health.retry_seconds` (default 120). If a check still fails, the bar turns orange, the label says **Needs attention**, and rollback steps are printed.

## Extra checks you can add

Add tables under `health.checks` in the config.

**Service** — is a systemd service running?

```toml
[[health.checks]]
type = "service"
name = "pipewire"
user = true
required = true
```

`user = true` checks a user service. `user = false` checks a system service.

**Port** — is something listening on this computer?

```toml
[[health.checks]]
type = "port"
host = "127.0.0.1"
port = 5432
name = "local-postgres"
required = false
```

**URL** — does an HTTP or HTTPS address respond?

```toml
[[health.checks]]
type = "url"
url = "http://127.0.0.1:8080"
name = "local-app"
required = false
```

If `required` is false, the updater records whether the check passed **before** the update. If it was already failing then, a later failure is skipped so an unused service does not look like an update break.

## Quiet hours

Quiet hours are separate from waits. They only hold routine desktop notices, from 22:00 to 08:00 by default. The bar still updates. Urgent failures still notify.
