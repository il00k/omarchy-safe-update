# Configuration

The config file is `~/.config/omarchy-safe-update/config.toml`.

Edit it with any text editor. After you change the schedule, run:

```bash
omarchy-safe-update timer apply
```

Unknown keys are ignored. A bad value stops the updater with a config error. The file is refused if it is a symlink. A leftover `[omakeel]` table is ignored. That hook is planned and not active in this version.

Fully automatic installs are locked off in this version. `mode = "automatic"` is rejected.

## Top level

| Setting | Default | What it does |
| --- | --- | --- |
| `mode` | `"notify"` | `notify` checks and tells you. `download` also tries to download packages ahead of time. `approve` does the same download step, then waits for you to approve the install. |

Example:

```toml
mode = "notify"
```

## `[schedule]`

| Setting | Default | What it does |
| --- | --- | --- |
| `on_calendar` | `"*-*-* 09:00:00"` | When the daily check runs. This is a systemd calendar time. |
| `randomized_delay` | `"15m"` | Extra random wait after that time, so many computers do not check at once. |
| `retry_minutes` | `15` | How soon a blocked check or waiting install is tried again. The retry timer stays off until a run is actually deferred. Must be 5 to 180. |
| `check` | `"daily"` | Present for readability. The timer uses `on_calendar`. |
| `install_window` | `"anytime"` | Reserved. This version does not auto-install in a window. |
| `install_days` | `["sun"]` | Reserved. Not used while installs wait for approval. |
| `install_hour` | `14` | Reserved. Not used while installs wait for approval. |

Example:

```toml
[schedule]
on_calendar = "*-*-* 09:00:00"
randomized_delay = "15m"
retry_minutes = 15
```

## `[categories]`

`true` means "include this in the check and, after you approve, in the install when this app can do that safely."

| Setting | Default | What it does |
| --- | --- | --- |
| `system` | `true` | Official Arch packages. |
| `omarchy` | `true` | Omarchy's own update. System packages and Omarchy update together. Both must be on to install. |
| `aur` | `true` | AUR packages, checked with `yay` or `paru`. Omarchy's update installs these. |
| `mise` | `true` | Dev tools from `mise`. Omarchy's update installs these. |
| `flatpak` | `true` | Flatpak apps. After `omarchy update`, this app runs `flatpak update -y` if Flatpak is installed. |
| `snap` | `true` | Snap apps. After `omarchy update`, this app runs `snap refresh` if Snap is installed. |
| `plugins` | `false` | Omarchy plugins. Off means notify only. On means also run `omarchy plugin update` after approval. |
| `themes` | `false` | Omarchy themes. Off means notify only. On means also run `omarchy theme update` after approval. |
| `firmware` | `false` | Firmware. This app never installs firmware, even when this is on. If firmware is waiting, it tells you to run `omarchy-update-firmware`. Firmware alone does not start `omarchy update`. |
| `cleanup` | `false` | Shows the orphan package list in status when on. It does not turn orphan removal on or off: `omarchy update` always runs `omarchy-update-orphan-pkgs -y`, whatever this is set to. |
| `extra_apps` | `false` | Reserved. Not used in this version. |
| `self` | `false` | Reserved. This app does not update itself. |

If AUR or mise updates are waiting and you turned that category off, install is blocked until you turn it back on or update those tools yourself. System packages and Omarchy cannot be split: Omarchy's update always does both.

Example:

```toml
[categories]
system = true
omarchy = true
aur = true
plugins = false
themes = false
firmware = false
```

## `[wait]`

See [Wait-while conditions and health checks](wait-and-health.md).

| Setting | Default | What it does |
| --- | --- | --- |
| `enabled` | `true` | Master switch for battery, metered, fullscreen, idle, and process waits. Disk space is still checked. |
| `on_battery` | `true` | Wait while the computer is on battery. |
| `min_battery_percent` | `0` | If above 0, wait only when battery is below this percent. `0` means wait whenever on battery. |
| `metered` | `true` | Wait on a metered network, or when metered status cannot be read. |
| `fullscreen` | `true` | Wait while an app is fullscreen. |
| `idle_minutes` | `0` | If above 0, wait until the computer has been idle that long. `0` turns this off. |
| `processes` | `[]` | Wait while any of these process names are running. |
| `recheck_minutes` | `10` | Validated and stored. The retry timer currently uses `schedule.retry_minutes`. |

Example:

```toml
[wait]
enabled = true
on_battery = true
processes = ["steam", "obs"]
```

## `[quiet_hours]`

Quiet hours hold routine desktop notices. Failed installs, failed health checks, missing snapshots, and failed backups still notify.

| Setting | Default | What it does |
| --- | --- | --- |
| `enabled` | `true` | Turn quiet hours on or off. |
| `start` | `"22:00"` | Start time, 24-hour `HH:MM`. |
| `end` | `"08:00"` | End time, 24-hour `HH:MM`. Overnight ranges are allowed. |

Example:

```toml
[quiet_hours]
enabled = true
start = "22:00"
end = "08:00"
```

## `[backup]`

| Setting | Default | What it does |
| --- | --- | --- |
| `keep` | `5` | How many `~/.config` backups to keep. Must be 1 to 30. |
| `require_snapshot` | `true` | Omarchy's `omarchy update` takes the snapshot; this app never does. When `true`, the install stops before it starts if Snapper, its `root` config, or `omarchy-snapshot` is missing. When `false`, the install goes ahead with a warning. Either way, status says afterwards whether a new snapshot was taken. |

Example:

```toml
[backup]
keep = 5
require_snapshot = true
```

## `[health]`

| Setting | Default | What it does |
| --- | --- | --- |
| `network` | `true` | After an update, check that the computer can reach the network. |
| `display` | `true` | Check that a display is working. |
| `shell` | `true` | Check that the Omarchy shell is running. |
| `retry_seconds` | `120` | Keep retrying failed checks for this many seconds. Must be 0 to 600. |
| `checks` | `[]` | Extra checks you add. See below. |

Extra check types:

```toml
[[health.checks]]
type = "service"
name = "pipewire"
user = true
required = false

[[health.checks]]
type = "port"
host = "127.0.0.1"
port = 5432
name = "local-postgres"
required = false

[[health.checks]]
type = "url"
url = "https://example.com"
name = "example"
required = true
```

Port checks may only target this computer (`127.0.0.1`, `::1`, or `localhost`). If `required` is false and the check was already failing before the update, a later failure is skipped.

## `[notifications]`

| Setting | Default | What it does |
| --- | --- | --- |
| `desktop` | `true` | Show desktop notices. |

## `[accessibility]`

These settings change how status looks and how notices read. They do not change when updates install.

Every option is off on a fresh install, so the default look follows your Omarchy theme. Status never relies on color alone: the bar text always shows a shape and words, and the status window and tooltip always use words. Turning an option on adds emphasis on top of that.

| Setting | Default | What it does |
| --- | --- | --- |
| `color_palette` | `"theme"` | `theme` follows your Omarchy theme colors. `colorblind-safe` uses blue, orange, and gray. More palettes can be added later. |
| `status_text_labels` | `false` | Add the meaning of the color in words to the bar text, for example `(attention)`. Words are always shown in the tooltip and the status window. |
| `high_contrast` | `false` | Draw the bar icon larger. The icon already uses the theme foreground color. |
| `distinct_shapes` | `false` | Use larger, bolder shapes in the bar text. Each state already has its own shape. |
| `large_text` | `false` | Use larger text on the bar status. |
| `plain_notifications` | `false` | Start desktop notices with "Safe Update:" and end them with a full stop. Notices never rely on emoji alone. |
| `reduced_motion` | `false` | Do not pulse the icon while a check is running. |

On current Omarchy, the bar widget also lists these look settings in the plugin settings when the shell shows them. The config file remains the lasting copy.

Example:

```toml
[accessibility]
color_palette = "theme"
status_text_labels = false
high_contrast = false
distinct_shapes = false
large_text = false
plain_notifications = false
reduced_motion = false
```

## `[disk]`

| Setting | Default | What it does |
| --- | --- | --- |
| `min_free_gb` | `10` | Wait if free space on `/` is under this many GB. Must be 1 to 500. Disk space is checked even when other waits are off. |

## `[approval]`

| Setting | Default | What it does |
| --- | --- | --- |
| `expires_hours` | `24` | An approval that has not started installing expires after this many hours. Must be 1 to 168. |

## `[later]`

| Setting | Default | What it does |
| --- | --- | --- |
| `phone_approval` | `false` | Locked off. Approval happens on this computer. |
| `multi_machine` | `false` | Locked off. Each computer is approved on its own. |

## `[pause]`

Pause is a command, not a lasting config switch. Use `omarchy-safe-update pause` and `omarchy-safe-update resume`.
