# Troubleshooting and FAQ

## The command is not found

The installer puts the command in `~/.local/bin`. Open a new terminal, or add that folder to your path, then run `omarchy-safe-update status`.

## The app is missing from the app menu

The installer adds `~/.local/share/applications/omarchy-safe-update.desktop`. Open a new app menu, or log out and back in. You can also run `omarchy-safe-update menu`.

## The bar icon is missing

On current Omarchy, the installer rescans plugins and enables the widget. If install says the bar widget was not enabled, run:

```bash
omarchy-shell shell rescanPlugins
omarchy plugin enable io.github.il00k.safe-update
```

If the icon is still missing, log out and back in, or restart the shell. Confirm the plugin folder exists:

`~/.config/omarchy/plugins/io.github.il00k.safe-update`

## Status says "Not checked yet"

Run:

```bash
omarchy-safe-update check
```

The app does not claim the computer is up to date before the first check.

## Check failed: checkupdates is not installed

Install `pacman-contrib`, which provides `checkupdates`. Omarchy usually already has it.

## The bar is orange and says Waiting

A wait-while condition is active. Read the detail line. Common reasons:

- the laptop is on battery
- the network is metered, or metered status could not be read
- an app is fullscreen
- a listed process is running
- free disk space is under the configured limit

Plug in, leave the metered network, close the app, or free disk space. The retry timer will check again and notify you when the wait is over; then approve again to install. You can also run `omarchy-safe-update status` to see the reasons.

## I approved, but nothing installed

Approval can wait for the same conditions. Status will say **Waiting**. If approval expired, approve again.

If AUR or mise updates are waiting and you turned that category off, install stays blocked until you turn it back on.

## Password prompt never appears in the background

That is intentional. Background jobs never prompt. Approve from a terminal, then type your password in Omarchy's window.

## Download helper failed

Notify-only does not need the helper. If you turned on download mode:

```bash
omarchy-safe-update helper status
omarchy-safe-update helper install
```

Background downloads use `sudo -n`. If sudo would ask for a password, the download fails cleanly and the update can still be installed later.

## Install stopped: Snapper isn't configured

Omarchy's update takes a Snapper snapshot first, but only when Snapper and its `root` config are set up. The message names what is missing. To set it up:

```bash
sudo pacman -S snapper    # only if snapper is missing
sudo bash -euo pipefail "${OMARCHY_PATH:-/usr/share/omarchy}/install/config/snapper.sh"
```

Or set `backup.require_snapshot = false` only if you accept installing without a rollback point.

## Update failed: a package conflict

pacman found two packages that conflict and needs you to choose which one to keep. Omarchy's update ran with `-y`, so it could not ask. Nothing was installed. Run `omarchy update` in a terminal yourself and answer pacman's question, then run `omarchy-safe-update check`.

## Update failed: an Omarchy update is already running

Pre-flight found Omarchy's update lock held, or `omarchy update` said another update is running. Wait for it to finish, then check again.

## Finished with warnings

`omarchy update` exited 0, but its log for this run shows that some mise tools or AUR packages could not be updated, that it continued without a snapshot, that this app could not confirm a snapshot although Snapper is set up, or that the initramfs may not have been generated (check the log before you reboot). The status detail names each one with its retry command, such as `omarchy update mise` or `omarchy update aur pkgs`.

## Needs attention after `omarchy update` exited with an error

Packages had already changed, so this app ran the health checks and shows the reason and rollback steps. If Omarchy says the boot files did not pass verification, do not reboot until `omarchy update` completes. See [Rollback and recovery](rollback.md).

## The status window does not float

The installer writes `~/.config/hypr/omarchy-safe-update.lua` but does not edit `hyprland.lua`, because `omarchy-refresh-hyprland` overwrites that file. Add this line to `~/.config/hypr/hyprland.lua`:

```lua
require("hypr.omarchy-safe-update")
```

Add it again after running `omarchy-refresh-hyprland`.

## Health checks failed

```bash
omarchy-safe-update health
omarchy-safe-update rollback
```

See [Rollback and recovery](rollback.md).

## Config error

The message names the bad setting. Common mistakes:

- `mode = "automatic"` is locked off
- a process name with spaces
- a quiet-hours time that is not `HH:MM`
- a health port that is not on this computer

## Pause did not work

Pause accepts `1d`, `1w`, or no duration. Other values such as `2d` are rejected.

## Timer apply refused to overwrite a unit file

This app will not replace a systemd user unit it does not own. Rename or remove the foreign file only if you know it is leftover from something else, then run `omarchy-safe-update timer apply` again.

## Uninstall left files behind

The uninstaller keeps your config and history on purpose. It also leaves a helper or sudoers file if it cannot remove them without a password, and it prints the exact `sudo rm` command.

## FAQ

**Does this replace `omarchy update`?**  
No. After you approve, this app runs Omarchy's own update.

**Will it install updates while I am away?**  
Not in this version. Fully automatic installs are locked off.

**Can I approve from my phone?**  
No. Approval happens on this computer.

**Can several computers share one approval?**  
No. Approve each computer yourself.

**Does it update firmware?**  
It can tell you firmware is waiting. Installing firmware stays a separate Omarchy step: `omarchy-update-firmware`.

**Does `cleanup = false` stop orphan removal?**  
No. `omarchy update` always runs `omarchy-update-orphan-pkgs -y`. The `cleanup` setting only controls whether the orphan list shows in status.

**Will Omarchy ask me to approve again, or to reboot?**  
No. This app runs `omarchy update -y` after your approval, so Omarchy skips its own start prompt and prints a "reboot later" note instead of a reboot prompt. Status tells you when a restart is needed.

**Does it send data anywhere?**  
No telemetry. Checks may contact the same package sources Omarchy already uses, and may read Arch news headlines.

**Where is the config?**  
`~/.config/omarchy-safe-update/config.toml`

**Where are backups?**  
`~/.local/state/omarchy-safe-update/backups/`
