# Changelog

## 0.1.0 — unreleased

First version of Omarchy Safe Update.

- User-level installer, timers, and bar status. Notify-only by default.
- Checks for system, AUR, mise, Flatpak, Snap, firmware, plugins, and themes.
- Installs only after approval, through Omarchy's own `omarchy update`.
- Wait-while conditions, quiet hours, `~/.config` backup, health checks, and rollback guidance.
- Optional argument-less download helper with a private scratch database.
- Optional security-plugin hook, including OmaKeel, is planned after v1. It is not part of this version.
- Profiles for a single laptop, developer, gamer, and multi-machine note.
- Documentation in `docs/`, plus security, contributing, and repository templates.
- Firmware stays a separate Omarchy step. Metered checks accept ordinary `nmcli` output. Cancel, pause, category updates, and config restore fail closed instead of reporting a false success.
- Accessibility look settings are optional. The default palette follows the Omarchy theme. Colorblind-safe blue/orange/gray, labels, shapes, contrast, larger text, plain notifications, and reduced motion can be toggled.
