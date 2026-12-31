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
        ├── backup.py, snapshot.py, health.py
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
| `lib/osu/health.py` | Read-only post-update checks. |
| `lib/osu/omakeel.py` | Planned OmaKeel hook. Present in the repo, not called by the v1 update flow. |
| `lib/osu/timer.py` | systemd user units. Refuses unmanaged unit files. |
| `plugin/` | Omarchy bar widget `io.github.il00k.safe-update`. |
| `waybar/` | Optional Waybar module and colors. |
| `install.sh` / `uninstall.sh` | User-level install and removal. No network downloads. |

## Install path

1. User runs `approve` in a terminal and types `yes`.
2. Wait-while conditions must be clear. If they are not, the retry timer re-checks them, but a timer never installs: when the wait clears it notifies and sets the state back to ready, and the user approves again in the approval terminal.
3. Snapshot support is checked when required. Omarchy's own snapshot attempt does not count, because `omarchy update` continues when it fails. Only an active, unmasked snap-pac `PreTransaction` hook replaces this app's own `sudo snapper create`; otherwise the app takes the snapshot and stops if it fails.
4. Health baseline is recorded for optional checks.
5. `~/.config` is backed up.
6. `omarchy update` runs with no timeout, so a started update is never killed. The phase changes from `preparing` to `installing` only right before it starts.
7. Enabled Flatpak, Snap, plugin, and theme updates run after Omarchy succeeds.
8. Health checks run. Failure points at snapshot rollback and config restore.

`omarchy_update_argv()` returns `["omarchy", "update"]`. No environment variable can replace it or switch off a safety gate; tests patch the module instead.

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
