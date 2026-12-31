# Rollback and recovery

If an update leaves the computer in a bad state, you have two separate recoveries:

1. **System snapshot** — a Snapper snapshot from before the update, taken by this app or by an active snap-pac pacman hook. This restores the system, not your home folder.
2. **Config backup** — this app's copy of `~/.config`, taken just before install.

A snapshot does not restore `~/.config`. Restore the matching config backup if needed.

## Before install

If `backup.require_snapshot` is true (the default), install stops when Snapper or its `root` config is missing. Omarchy's own snapshot attempt does not count, because `omarchy update` carries on when it fails. Unless an active snap-pac `PreTransaction` hook takes the snapshot, this app runs `sudo snapper create` in the approval terminal first and stops the install if that fails.

Just before `omarchy update`, this app writes a backup of `~/.config` under:

`~/.local/state/omarchy-safe-update/backups/`

The newest backups are kept (`backup.keep`, default 5). The files are readable only by your user.

## See how to roll back

```bash
omarchy-safe-update rollback
```

That prints Omarchy's snapshot steps and the path of the latest config backup. It does not change the system.

Typical snapshot recovery:

- New installs: Super+Space, then **System > Snapshots**, and pick the snapshot from before the update.
- Or hold Space while the machine starts and choose that snapshot.
- Older Limine installs: press a key as Limine starts and pick the snapshot.

Then, if the snapshot looks right, make it the system with Omarchy's restore action.

## Restore `~/.config`

```bash
omarchy-safe-update restore-config
```

This uses the latest backup. Type `yes` to continue. To restore a specific archive:

```bash
omarchy-safe-update restore-config ~/.local/state/omarchy-safe-update/backups/config-YYYYMMDDTHHMMSSZ.tar.gz
```

Restore copies the backup into `~/.config` (or `XDG_CONFIG_HOME`). It refuses archives that try to write outside that folder, and it skips symlinks inside the archive. If a live config path is a symlink, restore replaces that symlink instead of writing through it. Extra files that were not in the backup are left in place.

## If health checks fail

The bar turns orange and says **Needs attention**. Read the failed check names, then:

```bash
omarchy-safe-update health
omarchy-safe-update rollback
```

Fix the failed item if it is simple, such as a service that needs a restart after a desktop update. If the computer is unusable, restore the snapshot, then restore `~/.config` if your settings look wrong.

## If `omarchy update` fails

The bar says **Failed**. Omarchy may already have made a snapshot. Do not start a second update until you know the first one stopped. Use `omarchy-safe-update rollback` and Omarchy's own recovery steps.

Cancel cannot stop an update that has already started. Let it finish, then recover if needed.

## History

```bash
omarchy-safe-update history
```

History is a short log of checks, installs, and health results. It is kept for about 90 days.
