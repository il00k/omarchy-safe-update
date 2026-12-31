# Omarchy Safe Update

A careful updater for Omarchy. It checks for updates in the background, tells you what is waiting, and installs only after you approve. Installation always goes through Omarchy's own `omarchy update`, so snapshots, boot checks, and restart prompts stay in place.

Out of the box it is **notify-only**. It does not install anything until you say so.

## Documentation

Full guides live in [`docs/`](docs/README.md). The GitHub Wiki mirrors the same pages.

- [Getting started](docs/getting-started.md) — install, first check, approving an update, uninstall
- [Configuration](docs/configuration.md) — every setting, its default, and an example
- [Profiles](docs/profiles.md) — single laptop, developer, multi-machine, gamer, Ryan's setup
- [Wait-while conditions and health checks](docs/wait-and-health.md)
- [Bar icon](docs/bar-icon.md) — icon states, the status window, and the optional colorblind-safe accents
- [Rollback and recovery](docs/rollback.md)
- [Security model](docs/security-model.md)
- [Troubleshooting and FAQ](docs/troubleshooting.md)
- [Architecture overview](docs/architecture.md)
- [Testing guide](docs/testing.md) — unit tests and the real-laptop checklist
- [Changelog](CHANGELOG.md)
- [Roadmap](docs/ROADMAP.md) — optional security-plugin hook, including OmaKeel, is planned after v1

## What you need

- Omarchy
- Python 3.11 or newer (already on Omarchy)
- `checkupdates` from `pacman-contrib` (Omarchy usually already has this)

## Install

Clone this repository, then run the installer as your normal user. Do not use a curl-to-shell installer.

```bash
git clone https://github.com/il00k/omarchy-safe-update.git
cd omarchy-safe-update
./install.sh
```

The installer:

- copies files into your home folder
- refuses to overwrite files it does not own
- does not use root
- does not download anything
- does not install the optional download helper
- adds an app menu entry with its own icon

After install:

```bash
omarchy-safe-update status
omarchy-safe-update check
```

On current Omarchy, a Safe Update icon appears on the bar, and **Safe Update** appears in the app menu. The icon uses a different shape for up to date, updates available, retry pending, and error. Click it to open the status window. See [Bar icon](docs/bar-icon.md).

If you still use Waybar, add the snippet from `~/.local/share/omarchy-safe-update/waybar/module.jsonc` and the colors from `waybar/style.css`.

## Everyday use

| What you want | What to do |
| --- | --- |
| See status | `omarchy-safe-update status` |
| Check now | `omarchy-safe-update check` |
| See status and approve | Click the bar icon, or run `omarchy-safe-update window` |
| Acknowledge blocking Arch news | Choose **Acknowledge news** in the status window, or run `omarchy-safe-update ack-news` (add `--id <post_id>` to acknowledge only specific posts) |
| Recover an interrupted update | `omarchy-safe-update recover` |
| Cancel before install starts | Right-click the bar icon, or run `omarchy-safe-update cancel` |
| Pause | `omarchy-safe-update pause 1d` |
| Resume | `omarchy-safe-update resume` |
| Change the schedule | Edit `~/.config/omarchy-safe-update/config.toml`, then run `omarchy-safe-update timer apply` |

When you approve, a terminal opens and runs `omarchy update`. Type your password there if Omarchy asks. This app never stores your password.

Cancel works only before installation starts. Once Omarchy's update is running, let it finish.

## Config and profiles

The config file is `~/.config/omarchy-safe-update/config.toml`.

Example profiles live in `share/profiles/`:

- `single-laptop.toml` — the default laptop setup
- `developer.toml` — wait for coding tools and a local database port
- `gamer.toml` — wait for games, launchers, and recording
- `multi-machine.toml` — staging across computers is not in this version
- `ryan.toml` — Example: Ryan's setup, with the colorblind-safe palette on

Copy a profile over your config if you want that starting point, then edit anything you like.

Firmware, plugins, and themes stay notify-only unless you turn them on. System packages and Omarchy update together.

## Optional download helper

Notify-only does not need root. If you later want packages downloaded ahead of time, install the optional helper yourself:

```bash
omarchy-safe-update helper install
```

The helper accepts no arguments, uses a private scratch database, and never installs packages. Background downloads use `sudo -n` and fail cleanly if that is not allowed. This project never offers a passwordless sudo rule for the whole update.

## Safety gates, health checks, and rollback

Before downloading or installing, Safe Update runs safety checks and shows them in the status window:

- **Arch news gate** — blocks approval when recent Arch Linux news requires manual intervention until you review and acknowledge it (`omarchy-safe-update ack-news`), or warns if the feed cannot be reached
- **Pre-flight checks** — checks AC/battery level, free disk space, pacman lock state, and keyring readiness
- **Risk flags and reboot badge** — shows old → new package versions, flags kernel, GPU driver, systemd, bootloader, and package-manager updates, and shows a **Reboot required** badge when a restart will be needed
- **Verified snapshot and `~/.config` backup** — ensures an active snap-pac `PreTransaction` hook or a verified `snapper create` snapshot plus a `~/.config` backup before `omarchy update`
- **Post-update health checks** — checks network, display, Omarchy shell, audio, failed systemd units, and custom service/port/URL checks, and highlights `.pacnew`/`.pacsave` files
- **Interrupted-update recovery** — detects interrupted updates and live vs. stale `/var/lib/pacman/db.lck` locks, guiding recovery via `omarchy-safe-update recover` without ever auto-deleting `db.lck`

If a health check fails, the status window lists the failing checks and units alongside rollback guidance:

```bash
omarchy-safe-update rollback
omarchy-safe-update recover
omarchy-safe-update restore-config
```

A snapshot restores the system, not your home folder. Restore `~/.config` from the matching backup if needed.

## Uninstall

```bash
./uninstall.sh
```

The uninstaller removes the program, timers, and bar plugin when they belong to this app. It also tries to remove the optional helper. If a helper or sudoers file is still present, it tells you the exact command to remove it. Your config and history are kept unless you delete them.

Removing the bar plugin through this uninstaller also disables the timers, so they are not left behind.

## Security model

See [SECURITY.md](SECURITY.md). Short version:

- user service, not a root daemon
- notify-only by default
- install only with `omarchy update`
- password typed by you, never stored
- background jobs use `sudo -n` or fail
- no telemetry

## Credits

Notify-only as a safe default, battery/metered/disk guards, careful systemd user units, and the optional argument-less download helper were informed by Brian Ward's [omarchy-auto-update](https://github.com/sumoward/omarchy-auto-update) (MIT, audited at `b2fbc7ba1f9a2e34f0d4d275b1ef59ed28fb5cad`). This project is an independent implementation. If any of his helper design is recognizable, his MIT copyright still applies to that idea's earlier expression; see his [LICENSE](https://github.com/sumoward/omarchy-auto-update/blob/main/LICENSE).

## Contributing and security

See [CONTRIBUTING.md](CONTRIBUTING.md) and [SECURITY.md](SECURITY.md). Report vulnerabilities with GitHub private vulnerability reporting, not a public issue.

## License


MIT. See [LICENSE](LICENSE).
