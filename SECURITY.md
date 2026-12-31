# Security

## Report a vulnerability

Please do not report security vulnerabilities in public issues.

Use GitHub private vulnerability reporting for this repository:
**Security → Report a vulnerability** on https://github.com/il00k/omarchy-safe-update.

Include a description of the issue, steps to reproduce, and the potential impact. Do not include passwords, tokens, or other secrets.

## Dependency updates

GitHub Dependabot manages dependency updates for this repository. [`.github/dependabot.yml`](.github/dependabot.yml) sets a weekly check for GitHub Actions. This project has no pip, npm, or Docker dependencies.

Dependabot waits 7 days after a release before it proposes that version. The wait is `cooldown.default-days` in `.github/dependabot.yml`. The cooldown applies to version updates only. Dependabot security updates do not wait.

Non-major GitHub Actions updates are grouped. Major updates stay ungrouped so a breaking change is reviewed on its own. The `github/codeql-action` steps have their own group, which includes major updates, so every step stays on one SHA.

GitHub Actions stay pinned to full commit SHAs. Each pin carries a version comment on the same line. Dependabot updates the SHA and the comment together, so `zizmor` still accepts the workflow.

## Security model

- The updater runs as your normal user under systemd user timers. It is never a root daemon.
- Notify-only is the default. Nothing is installed until you approve on this computer.
- Installation always runs Omarchy's own `omarchy update`. This app never installs packages with pacman or yay.
- After your one approval in this app, it runs `omarchy update -y`, so Omarchy does not ask a second time. Omarchy's own snapshot, boot checks, and sudo prompt stay in place. It never passes `--noconfirm`.
- This app never takes a snapshot and never runs `snapper` as root. It only checks, without sudo, that Omarchy's snapshot can work and whether a new one appeared.
- Your password is typed in Omarchy's prompt. It is never stored, logged, or sent anywhere.
- Background jobs never prompt for a password. Optional downloads use `sudo -n` and fail cleanly if that is not allowed.
- There is no passwordless sudo rule for the whole update.
- The optional download helper is off until you install it with explicit consent. It accepts no arguments and uses a private scratch database.
- Cancel works only before installation starts. An update in progress is never killed on a timeout.
- `~/.config` backups stay readable only by your user.
- Health checks only read status. They never stop or restart services.
- No telemetry.

## Branch protection

Protect `main` with required pull request reviews, required CI checks, and no force pushes. Do not allow merging until those checks pass. Repository settings are managed separately from this file.
