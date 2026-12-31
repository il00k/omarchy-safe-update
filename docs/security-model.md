# Security model

This page is the plain-language version. The shorter policy is in [SECURITY.md](../SECURITY.md).

## Report a problem

Do not open a public issue for a security problem. Use GitHub private vulnerability reporting: **Security → Report a vulnerability** on the repository.

## What this app is allowed to do

- Run as your normal user under systemd **user** timers. It is never a root daemon.
- Check for updates and show status.
- After you approve, run Omarchy's own `omarchy update`.
- Back up `~/.config` before install.
- Run read-only health checks after install.
- Optionally download packages ahead of time through a helper you install yourself.

## What this app will not do

- Install packages with pacman or yay on its own.
- Pass `--noconfirm` to Omarchy. This app runs `omarchy update -y` after your one approval here, so Omarchy does not ask a second time. Omarchy's own snapshot, boot-file checks, and sudo prompt stay in place.
- Take a snapshot itself or run `snapper` as root. Omarchy takes the snapshot; this app only reads, without sudo, whether a new one appeared.
- Store, log, or send your password.
- Prompt for a password in a background job.
- Offer a passwordless sudo rule for the whole update.
- Kill an update that has already started.
- Send telemetry.

## Approval

Notify-only is the default. Nothing is installed until you approve on this computer. Phone approval is locked off.

You type `yes` in a terminal on this computer. That is the only approval: Omarchy's update runs with `-y`, so it does not ask again. Then you type your password in Omarchy's sudo prompt if Omarchy asks.

An unused approval expires after `approval.expires_hours` (default 24). A later check, pause, or resume clears an old approval so it cannot start an install by surprise.

## Background jobs and sudo

Timers never prompt for a password. Optional downloads use `sudo -n` and fail cleanly if that is not allowed.

The optional download helper:

- is off until you install it with explicit consent
- accepts no arguments
- uses a private scratch database under `/run`
- does not refresh the real pacman sync database before Omarchy's update
- never installs packages

A sudoers line, if you add one, may grant passwordless access only to that helper. Review it with `visudo`. Never grant `NOPASSWD` for `omarchy update`.

## Files and ownership

- Config and state folders are private to your user.
- The installer refuses to overwrite files it does not own.
- Timer unit files are marked as managed by this app. Foreign unit files are left alone.
- Config backups skip unsafe archive paths and stay readable only by your user.
- The config file is refused if it is a symlink.

## Health checks and logs

Health checks only read status. They never stop or restart services. Port checks may only target this computer. The restart check reads `modules.builtin` ownership with `pacman -Qo`, Omarchy's `reboot-required` marker, and `/proc` for a replaced Hyprland binary.

After the update, this app reads `/tmp/omarchy-update.log` and `/var/log/pacman.log`. It opens them without following symlinks, refuses a `/tmp/omarchy-update.log` that another user owns, reads at most 8 MiB, and never writes to either. The Omarchy update lock is tested with a shared, non-blocking `flock` and is never created, truncated, or written.

## Cancel

Cancel works only before installation starts. Once Omarchy's update is running, let it finish, then use [Rollback and recovery](rollback.md) if needed.
