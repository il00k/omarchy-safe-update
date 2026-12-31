# Rollback and recovery

If an update leaves the computer in a bad state, you have two separate recoveries:

1. **System snapshot**: the Snapper snapshot that Omarchy's own `omarchy update` takes before it changes any package. This restores the system, not your home folder.
2. **Config backup**: this app's copy of `~/.config`, taken just before install.

A snapshot does not restore `~/.config`. Restore the matching config backup if needed.

## Before install

This app never takes a snapshot itself and never runs `snapper` as root. `omarchy update` runs `omarchy-snapshot create` first, so the snapshot comes from Omarchy.

Before the update, this app checks that Omarchy's snapshot can work:

- `/usr/bin/snapper` is installed
- Snapper has a `root` config (`/etc/snapper/configs/root`)
- `omarchy-snapshot` is on your path

When all three are there, status says **Omarchy will snapshot first.** When one is missing, status shows a warning that says which one and how to set Snapper up:

```bash
sudo pacman -S snapper    # only if snapper is missing
sudo bash -euo pipefail "${OMARCHY_PATH:-/usr/share/omarchy}/install/config/snapper.sh"
```

That warning never blocks a check or a download. With `backup.require_snapshot = true` (the default), the install itself stops before anything runs, so an update never starts without a rollback point. Set `backup.require_snapshot = false` only if you accept updating without one.

Just before `omarchy update`, this app writes a backup of `~/.config` under:

`~/.local/state/omarchy-safe-update/backups/`

The newest backups are kept (`backup.keep`, default 5). The files are readable only by your user.

## After install: was a snapshot taken?

Omarchy continues its update when its snapshot fails, so this app checks afterwards. It lists the root snapshot numbers before and after the update, without sudo, from the first place it can read:

1. `snapper -c root list` (works only when Snapper allows your user; the only source that tells Omarchy's snapshot from snap-pac's)
2. `/.snapshots` (usually readable only by root)
3. `/var/lib/omarchy/boot/entries`, the snapshot boot entries Omarchy keeps for systemd-boot

Other snapshots can appear during the same update: snap-pac's pre and post pair around each pacman transaction, a timeline snapshot, or one made by hand. They may already hold package changes, so the newest number is never taken as Omarchy's. Omarchy snapshots before its first package step, so only the earliest new snapshot can be its pre-update one. From every source, a number is named only when Omarchy's output shows it reached its snapshot step (`Create system snapshot`, or a later package step) and the start of that output was not lost. Without that evidence status is **Could not confirm**. The numbers must also run on from the baseline with no gap: a gap means a snapshot from this run was already removed, so the survivor may be a later one, and status then says a snapshot was taken without naming it. When snapper's list is readable, its type and cleanup columns pick Omarchy's (`single`, cleanup `number`): the earliest of that kind, as long as no pacman snapshot and no snapshot of unreadable type came before it. When the list shows new snapshots but none of Omarchy's kind, status is **No snapshot was taken**. From the other sources, which carry no type, a number is named only when exactly one new snapshot appeared and it is the very next number after the baseline. A new boot entry is never named when Omarchy said its own snapshot's boot entry failed. With several and no way to tell them apart, status says a snapshot was taken and points to `omarchy snapshot list` instead of naming one. If Omarchy printed that it continued without a snapshot, no new snapshot is offered for rollback.

If none of these show a new number, it falls back to what Omarchy printed in `/tmp/omarchy-update.log` for this run, in your Omarchy language.

Status then says one of:

- **Omarchy took snapshot N before the update.** The number is stored as `snapshot_number`.
- **Omarchy took a snapshot, but which one is unclear.** No number is stored; find it with `omarchy snapshot list`.
- **Omarchy reported a new snapshot** but its number could not be read without sudo. This includes a snapshot whose systemd-boot entry could not be built: the snapshot exists, but it may be missing from the boot menu, so find it with `omarchy snapshot list`.
- **No snapshot was taken.** Rollback to a snapshot is not offered.
- **Could not confirm.** Rollback steps are shown, with a note to check the boot menu's snapshot list.

When Snapper was set up but no new snapshot was seen, a successful update is reported as **Finished with warnings**, never as a clean finish. The transcript keeps the first and last 4 MiB of a very long run, so the snapshot result printed at the start is still found.

## See how to roll back

```bash
omarchy-safe-update rollback
```

That prints the snapshot steps for both boot loaders Omarchy supports, the one this computer uses first, with the last snapshot number filled in when it is known. It also prints the path of the latest config backup. It does not change the system.

**Limine:**

1. Reboot and open **Snapshots** in the Limine boot menu.
2. Pick the snapshot from before the update.
3. Once it boots and looks right, make it permanent: `omarchy snapshot restore`

**systemd-boot:**

1. Boot it once: `omarchy snapshot boot <N>`
2. Once it looks right, make it permanent: `omarchy snapshot restore <N>`

`omarchy snapshot list` shows the snapshot numbers. From Omarchy you can also use Super+Space, then **System > Snapshots**.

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

## If `omarchy update` stops with an error

This app reads `/var/log/pacman.log` before and after the run to tell two cases apart:

- **No package changed** (for example a package conflict, too little free space, or another Omarchy update already running). Status says **Failed** or **Package conflict**, gives the reason, and says nothing was installed. For a package conflict, run `omarchy update` in a terminal yourself so pacman can ask which package to keep.
- **Packages already changed** (for example Omarchy's boot-file check failed after the upgrade, or the update was interrupted, hung up, or terminated). Status says **Needs attention**. This app never says "nothing was installed" here. It runs the health checks and shows the exact reason and the rollback steps. If the boot files did not pass verification, do not reboot until `omarchy update` completes.

If `pacman.log` cannot be read, this app assumes packages may have changed. When Omarchy says another update is already running (it prints that to the terminal, before its log starts), this run changed nothing, so any `pacman.log` lines belong to the other update and are never checked or claimed. After a failed run, the restart notice and news window are based only on what `pacman.log` shows actually changed, not on the planned list.

Do not start a second update until you know the first one stopped. Cancel cannot stop an update that has already started. Let it finish, then recover if needed.

## History

```bash
omarchy-safe-update history
```

History is a short log of checks, installs, snapshots, warnings, and health results. It is kept for about 90 days.
