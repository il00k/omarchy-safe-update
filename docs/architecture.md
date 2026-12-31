# Architecture overview

This page is for contributors. Users can start with [Getting started](getting-started.md).

## Shape

Omarchy Safe Update is a user-level Python app. It is not a root daemon.

```
timer / bar / CLI
        │
        ▼
   lib/osu/cli.py
        │
        ▼
   lib/osu/flow.py     check → optional download → approve → wait → backup → omarchy update → health
        │
        ├── check.py, conditions.py, download.py, helper.py
        ├── preflight.py, backup.py, snapshot.py, updatelog.py, health.py
        └── state.py, notify.py, timer.py
```

Install copies `lib/osu` into `~/.local/share/omarchy-safe-update` and links `~/.local/bin/omarchy-safe-update`.

## Main pieces

| Path | Role |
| --- | --- |
| `bin/omarchy-safe-update` | User wrapper. Refuses to run as root. |
| `lib/osu/cli.py` | Commands: `tick`, `check`, `status`, `approve`, `cancel`, and the rest. |
| `lib/osu/flow.py` | State machine for check, wait, approve, install, health, pause, and cancel. |
| `lib/osu/config.py` | TOML load, defaults, and validation. `mode = "automatic"` is rejected. |
| `lib/osu/check.py` | Read-only update checks. Does not refresh the real pacman database. |
| `lib/osu/conditions.py` | Battery, metered network, fullscreen, idle, processes, disk. |
| `lib/osu/download.py` | Optional pre-download. Never installs. |
| `helpers/omarchy-safe-update-download` | Argument-less root helper with a private scratch dbpath. |
| `lib/osu/backup.py` | `~/.config` archives and restore. |
| `lib/osu/preflight.py` | Pre-flight rows: power, free space, the Omarchy update lock, the pacman lock, and Snapper readiness. |
| `lib/osu/snapshot.py` | Checks that Omarchy's own snapshot can be taken, confirms afterwards whether it was, and prints Limine and systemd-boot rollback steps. Never runs snapper as root. |
| `lib/osu/updatelog.py` | Reads this run's part of `/tmp/omarchy-update.log` and `/var/log/pacman.log` to tell a clean success from warnings, and "nothing installed" from a half-finished update. |
| `lib/osu/health.py` | Read-only post-update checks, including the same restart checks as `omarchy-update-restart`. |
| `lib/osu/omakeel.py` | Planned OmaKeel hook. Present in the repo, not called by the v1 update flow. |
| `lib/osu/timer.py` | systemd user units. Refuses unmanaged unit files. |
| `plugin/` | Omarchy bar widget `io.github.il00k.safe-update`. |
| `install.sh` / `uninstall.sh` | User-level install and removal. No network downloads. |

## Install path

1. User runs `approve` in a terminal and types `yes`.
2. Wait-while conditions must be clear. If they are not, the retry timer re-checks them, but a timer never installs: when the wait clears it notifies and sets the state back to ready, and the user approves again in the approval terminal.
3. Pre-flight checks run, including the Omarchy update lock (`${XDG_RUNTIME_DIR:-/tmp/omarchy-$UID}/omarchy-update.lock`, tested with a non-blocking `flock`) and Omarchy's 10 GiB free-space gate (skipped when `OMARCHY_UPDATE_FORCE=1`).
4. Snapper readiness is checked without root. This app never takes a snapshot: `omarchy update` runs `omarchy-snapshot create` first. With `backup.require_snapshot = true` the install stops here when Snapper or its root config is missing.
5. Health baseline is recorded for optional checks.
6. `~/.config` is backed up.
7. The readable root snapshot numbers and the sizes of `/tmp/omarchy-update.log` and `/var/log/pacman.log` are recorded. Then the Omarchy update lock and the pacman lock are checked again, so another update or pacman transaction that started during the backup, news refresh, or baseline read stops this one before it starts.
8. `omarchy update -y` runs with no timeout, so a started update is never killed. The phase changes from `preparing` to `installing` only right before it starts. `-y` means the user's single approval in this app is the only prompt, and `OMARCHY_UPDATE_UNATTENDED=1` makes Omarchy print "reboot later" instead of offering a reboot that would end this process before its health checks.
9. The run's log slices are read. pacman.log changes count as this run's only when this run's own output shows Omarchy's package step and pacman did not refuse it for a lock. Otherwise they are reported as unattributed: never "nothing was installed" and never "packages changed". The restart check uses every changed package, not only the first 200 kept for display. A non-zero exit with no pacman change is reported as "nothing was installed" with the exact reason (package conflict, free space, lock). A non-zero exit after packages changed goes on to health checks and rollback guidance. A zero exit with mise or AUR warnings is reported as **Finished with warnings**.
10. The snapshot numbers are compared with the ones from before the update. Only the earliest new snapshot can be Omarchy's pre-update one (see `docs/rollback.md`), and with several that cannot be told apart no number is named.
11. Enabled Flatpak, Snap, plugin, and theme updates run after Omarchy succeeds.
12. Health checks run. Failure points at snapshot rollback and config restore.

`omarchy_update_argv()` returns `["omarchy", "update", "-y"]`. No environment variable can replace it or switch off a safety gate; tests patch the module instead. `tests/test_upstream_assumptions.py` pins every Omarchy behavior this flow relies on, and checks it against a local Omarchy checkout when one is on disk.

## State and files

| Location | Contents |
| --- | --- |
| `~/.config/omarchy-safe-update/config.toml` | User config |
| `~/.local/state/omarchy-safe-update/state.json` | Internal state |
| `~/.local/state/omarchy-safe-update/status.json` | Public status for the bar |
| `~/.local/state/omarchy-safe-update/history.jsonl` | Short history |
| `~/.local/state/omarchy-safe-update/backups/` | Config archives |
| `~/.config/systemd/user/omarchy-safe-update.*` | User timer units |

Writes go through atomic replace. Config and state directories are mode `0700`. Backups are mode `0600`.

## Safety rules for changes

- Keep notify-only as the default.
- Never store a password.
- Background privileged work uses `sudo -n` or fails.
- Do not add a passwordless sudo rule for `omarchy update`.
- Do not bypass `omarchy update`.
- Do not overwrite files the installer does not own.
- Health checks stay read-only.
- Cancel must not kill an update that has started.

## Tests

See [Testing guide](testing.md). Tests mock `omarchy update` and use a temporary home. They do not need a real Omarchy laptop.
