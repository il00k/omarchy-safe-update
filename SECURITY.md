# Security

## Reporting a vulnerability

Please do not open a public issue for a security problem.

Use GitHub private vulnerability reporting for this repository:
**Security → Report a vulnerability**.

Include what happened, how to reproduce it, and the impact.

## Security model

- The updater runs as your normal user under systemd user timers. It is never a root daemon.
- Notify-only is the default. Nothing is installed until you approve on this computer.
- Installation always runs Omarchy's own `omarchy update`. This app never installs packages with pacman or yay.
- Current Omarchy accepts `omarchy update` and `omarchy update -y`. This app runs `omarchy update` so Omarchy's own confirmation, snapshot, and boot checks stay in place. It never passes `--noconfirm`.
- Your password is typed in Omarchy's prompt. It is never stored, logged, or sent anywhere.
- Background jobs never prompt for a password. Optional downloads use `sudo -n` and fail cleanly if that is not allowed.
- There is no passwordless sudo rule for the whole update.
- The optional download helper is off until you install it with explicit consent. It accepts no arguments and uses a private scratch database.
- Cancel works only before installation starts. An update in progress is never killed on a timeout.
- `~/.config` backups stay readable only by your user.
- Health checks only read status. They never stop or restart services.
- No telemetry.

## Branch protection

Protect `main` with required pull request reviews, required CI checks (`test` and `codeql`), and no force pushes. Do not allow merging until those checks pass.
