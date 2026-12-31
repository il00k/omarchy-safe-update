# Profiles

Profiles are starting points. Copy one over your config if you want that setup, then edit anything you like.

Installed copies live in `~/.local/share/omarchy-safe-update/share/profiles/`. In this repository they live in `share/profiles/`.

```bash
cp ~/.local/share/omarchy-safe-update/share/profiles/developer.toml \
  ~/.config/omarchy-safe-update/config.toml
omarchy-safe-update timer apply
```

Every profile keeps `mode = "notify"`. Nothing installs until you approve. The profiles below include single laptop, developer, gamer, multi-machine, and Example: Ryan's setup.

## Single laptop

File: `single-laptop.toml`

This matches the default laptop setup:

- notify only
- wait on battery
- wait on a metered network
- wait while an app is fullscreen
- no extra process list

Use this if you want the out-of-the-box behavior after you have edited the config and want to start over.

## Developer

File: `developer.toml`

Same notify-only default, plus waits while these are running:

- `cursor`
- `code`
- `zoom`
- `slack`

It also adds an optional health check for a local Postgres port (`127.0.0.1:5432`). That check is not required. If Postgres was already down before the update, a later failure is skipped.

Add your own process names and health checks after you copy the profile.

## Gamer

File: `gamer.toml`

Same notify-only default, plus waits while these are running:

- `steam`
- `lutris`
- `obs`

Firmware and themes stay notify-only. Fullscreen wait stays on, so a fullscreen game also holds the update.

## Multi-machine

File: `multi-machine.toml`

Staging across computers is **not in this version**. Phone approval is also off.

Keep each computer on notify-only and approve each one yourself. The profile exists so the setting is visible and stays locked off:

```toml
[later]
multi_machine = false
phone_approval = false
```

## Example: Ryan's setup

File: `ryan.toml`

This is the owner's example setup:

- notify only
- colorblind-safe palette on (`blue` / `orange` / `gray`)
- colorblind-safe accents on; the bar still uses shapes, and the words stay in the tooltip and status window
- distinct shapes on
- plain notifications on

Copy `ryan.toml` if you want that look. It is an opt-in example, not a default: a fresh install has every accessibility option off and follows the Omarchy theme.

## After you copy a profile

1. Open `~/.config/omarchy-safe-update/config.toml`.
2. Change anything that does not match this computer.
3. Run `omarchy-safe-update timer apply` if you changed the schedule.
4. Run `omarchy-safe-update check` to see the new status.
