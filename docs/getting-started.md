# Getting started

Omarchy Safe Update watches for updates, tells you what is waiting, and installs only after you approve. Out of the box it is **notify-only**. It does not install anything until you say so.

Installation always goes through Omarchy's own `omarchy update -y` after your one approval here. That keeps Omarchy's snapshot, boot checks, and sudo prompt in place. Omarchy prints a "reboot later" note instead of a reboot prompt, so this app's health checks still run.

## What you need

- Omarchy
- Python 3.11 or newer (already on Omarchy)
- `checkupdates` from `pacman-contrib` (Omarchy usually already has this)

## Install

Clone this repository, then run the installer as your normal user. Do not use a curl-to-shell installer. Do not run the installer as root.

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
- rescans the Omarchy plugin list and enables the bar widget, and prints the error if that fails
- adds **Safe Update** to the app menu, with its own icon
- writes a Hyprland rule to `~/.config/hypr/omarchy-safe-update.lua` so the status window floats and opens in the center of the screen. It does not edit `hyprland.lua`, because `omarchy-refresh-hyprland` overwrites it. Add `require("hypr.omarchy-safe-update")` to `~/.config/hypr/hyprland.lua` yourself, and again after a refresh.

After install, make sure `~/.local/bin` is on your path, then:

```bash
omarchy-safe-update status
omarchy-safe-update check
```

On current Omarchy, a **Safe Update** icon appears on the bar. See [Bar icon](bar-icon.md).

You can also open **Safe Update** from the app menu (Super+Space). It opens the bar popup when the shell is running. Otherwise it opens a terminal menu.

## First check

`omarchy-safe-update check` looks for updates now. It does not install anything.

You should see one of these:

- **Not checked yet** — no check has run
- **No updates** — this computer is up to date
- **Updates ready** — packages or other enabled categories are waiting
- **Notices** — firmware, plugins, or themes are waiting, but those stay notify-only unless you turn them on
- **Check failed** — a check tool could not run; the message says why

A background timer also checks on the schedule in your config. The default is daily at 09:00, with up to 15 minutes of random delay so many computers do not all check at once.

## Approving an update

When updates are ready:

1. Click the bar icon, or run `omarchy-safe-update window`.
2. Read the list. Choose **Update / Approve**, then **Confirm**.
3. A terminal runs `omarchy update -y`. Type your password there if Omarchy asks.
4. After Omarchy finishes, health checks run. If they pass, the bar goes gray.

This app never stores your password.

Cancel works only **before** installation starts. Right-click the bar icon, or run `omarchy-safe-update cancel`. Once Omarchy's update is running, let it finish.

If the computer is busy, on battery, or on a metered network, approval waits. See [Wait-while conditions and health checks](wait-and-health.md).

## Pause and resume

```bash
omarchy-safe-update pause 1d
omarchy-safe-update pause 1w
omarchy-safe-update pause
omarchy-safe-update resume
```

`pause` with no duration stays paused until you resume. A manual check does not clear a pause.

## Optional download helper

Notify-only does not need root. If you later want packages downloaded ahead of time, install the optional helper yourself:

```bash
omarchy-safe-update helper install
```

The helper accepts no arguments, uses a private scratch database, and never installs packages. Background downloads use `sudo -n` and fail cleanly if that is not allowed. This project never offers a passwordless sudo rule for the whole update.

To download ahead of time, set `mode = "download"` or `mode = "approve"` in the config. See [Configuration](configuration.md).

## Change the schedule

Edit `~/.config/omarchy-safe-update/config.toml`, then:

```bash
omarchy-safe-update timer apply
```

## Uninstall

From the cloned repository:

```bash
./uninstall.sh
```

The uninstaller removes the program, timers, bar plugin, and app menu entry when they belong to this app. It also tries to remove the optional helper. If a helper or sudoers file is still present, it tells you the exact command to remove it.

Your config and history are kept unless you delete them:

- `~/.config/omarchy-safe-update`
- `~/.local/state/omarchy-safe-update`
- `~/.cache/omarchy-safe-update`

Removing the bar plugin through this uninstaller also disables the timers, so they are not left behind.

## Next

- [Configuration](configuration.md)
- [Profiles](profiles.md)
- [Troubleshooting and FAQ](troubleshooting.md)
