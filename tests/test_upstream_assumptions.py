"""Pin every assumption this app makes about Omarchy's own update pipeline.

Each test checks two things:

1. Pinned fixtures: the values this app relies on, written out here. These
   always run, so CI without an Omarchy checkout still catches a change on
   this side.
2. The reference checkout, when it is on disk: the same facts read from
   Omarchy's sources, so a change upstream fails here first.

The reference checkout is only ever read. Nothing in it is run, sourced, or
installed.
"""

from __future__ import annotations

import json
import os
import re
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "lib"))

from osu import flow, health, preflight, snapshot, updatelog  # noqa: E402

DEFAULT_REFERENCE = Path("/home/il00k/Work/omacom/omarchy-integration-20261231")


def reference() -> Path | None:
    override = os.environ.get("OSU_OMARCHY_REFERENCE")
    path = Path(override) if override else DEFAULT_REFERENCE
    return path if (path / "bin" / "omarchy-update").is_file() else None


REF = reference()


def ref_text(relative: str) -> str:
    assert REF is not None
    return (REF / relative).read_text(encoding="utf-8")


# Pinned upstream facts. Update these together with the code that uses them.
UPDATE_SCRIPT_LINES = (
    '[[ ${1:-} != "-y" ]] || export OMARCHY_UPDATE_UNATTENDED=${OMARCHY_UPDATE_UNATTENDED:-1}',
    'if [[ ${1:-} == "-y" ]] || omarchy-update-confirm; then',
    'exec env OMARCHY_UPDATE_LOGGED=1 SHELL=/usr/bin/bash script -qefc "$script_command" "/tmp/omarchy-update.log"',
    "if [[ -z ${OMARCHY_UPDATE_LOGGED:-} ]]; then",
    "omarchy-update-requires-free-space",
    "omarchy-snapshot create || (($? == 127)) ||",
    "omarchy-update-orphan-pkgs -y",
    "omarchy-update-system-pkgs",
    "trap 'exit 129' HUP",
    "trap 'exit 130' INT",
    "trap 'exit 143' TERM",
    "omarchy-i18n update.miseFailed \"'omarchy update mise'\"",
    "omarchy-i18n update.aurFailed \"'omarchy update aur pkgs'\"",
    'omarchy-i18n update.bootUnverified "omarchy update"',
    '"$OMARCHY_PATH/bin/omarchy-update-restart" --reboot-only',
    "if ! omarchy-update-lock held; then",
)
SNAPSHOT_SCRIPT_LINES = (
    "if omarchy-cmd-missing snapper; then",
    "exit 127",
    'number=$(sudo snapper -c "$config" create -c number -d "$DESC" -p)',
    'STORE=${OMARCHY_BOOT_STORE:-/var/lib/omarchy/boot}',
    "awk -F'\\t' '$1 ~ /^snapshot-[0-9]+$/",
    "boot)",
    "restore)",
    'sudo bootctl set-oneshot "$entry"',
    "sudo limine-snapper-restore",
    'echo "$(omarchy-i18n snapshot.configure "sudo bash -euo pipefail \\"$OMARCHY_PATH/install/config/snapper.sh\\"")" >&2',
)
FREE_SPACE_LINES = (
    'if [[ ${OMARCHY_UPDATE_FORCE:-0} == "1" ]]; then',
    "df --output=avail --block-size=1 /",
    "(( available_bytes < 10 * 1024 * 1024 * 1024 )); then",
)
LOCK_LINES = (
    'lock_dir="${XDG_RUNTIME_DIR:-/tmp/omarchy-$EUID}"',
    'lock_path="$lock_dir/omarchy-update.lock"',
    'if ! flock -n "$OMARCHY_UPDATE_LOCK_FD"; then',
    'if [[ -L $lock_path || ( -e $lock_path && ! -f $lock_path ) ]]; then',
    'if [[ -d $lock_dir && ! -L $lock_dir && -O $lock_dir && $(stat -c %a -- "$lock_dir" 2>/dev/null || true) == "700" ]]; then',
    'echo "$(omarchy-i18n update.alreadyRunning)"',
)
RESTART_LINES = (
    'kernel_modules_path="${OMARCHY_KERNEL_MODULES_PATH:-/usr/lib/modules}"',
    'if [[ -f $kernel_modules_path/$running_kernel/modules.builtin ]] &&',
    'pacman -Qo -- "$kernel_modules_path/$running_kernel/modules.builtin" &>/dev/null; then',
    "elif [[ -f $HOME/.local/state/omarchy/reboot-required ]]; then",
    "done < <(pgrep -x Hyprland 2>/dev/null)",
    'if [[ $(readlink "/proc/$hyprland_pid/exe" 2>/dev/null) == *"(deleted)"* ]]; then',
    'if [[ ${OMARCHY_UPDATE_UNATTENDED:-0} == "1" ]]; then',
)
REFRESH_HYPRLAND_FILES = (
    "hypr/.luarc.json",
    "hypr/autostart.lua",
    "hypr/bindings.lua",
    "hypr/input.lua",
    "hypr/looknfeel.lua",
    "hypr/hyprland.lua",
    "hypr/monitors.lua",
)
I18N_LINES = (
    'language_file=${OMARCHY_LANGUAGE_FILE:-${XDG_CONFIG_HOME:-$HOME/.config}/omarchy/language}',
    "language_catalog=$i18n/$language/cli.json",
)


class UpdateCommandTests(unittest.TestCase):
    def test_single_approval_runs_omarchy_update_dash_y(self) -> None:
        self.assertEqual(flow.OMARCHY_UPDATE_ARGV, ("omarchy", "update", "-y"))
        self.assertEqual(flow.omarchy_update_env().get("OMARCHY_UPDATE_UNATTENDED"), "1")
        self.assertIn("OMARCHY_UPDATE_LOGGED", flow.UPDATE_ENV_DROP)
        self.assertIn("OMARCHY_UPDATE_LOCK_FD", flow.UPDATE_ENV_DROP)
        self.assertEqual(str(updatelog.OMARCHY_UPDATE_LOG), "/tmp/omarchy-update.log")
        self.assertEqual({flow.SIGNAL_EXITS[code] for code in (129, 130, 143)}, {"hung up (its terminal closed)", "interrupted", "terminated"})
        if REF:
            text = ref_text("bin/omarchy-update")
            for line in UPDATE_SCRIPT_LINES:
                with self.subTest(line=line):
                    self.assertIn(line, text)
            # The lock is taken before `script` opens the transcript, so
            # "already running" only reaches the terminal, never the log.
            self.assertLess(text.index("if ! omarchy-update-lock held; then"), text.index('script -qefc "$script_command"'))
            # Unverified boot files exit 1 after packages were already upgraded.
            tail = text[text.index("if (( boot_verified )); then") :]
            self.assertIn("exit 1", tail)

    def test_omarchy_dispatches_update_dash_y_to_omarchy_update(self) -> None:
        # `omarchy update -y` resolves to bin/omarchy-update with -y as $1.
        self.assertEqual(flow.OMARCHY_UPDATE_ARGV[2], "-y")
        if REF:
            header = ref_text("bin/omarchy-update").splitlines()[:8]
            self.assertIn("# omarchy:args=[-y]", header)
            self.assertIn('binary="omarchy-$(join_words "-" "${args[@]:0:prefix_count}")"', ref_text("bin/omarchy"))

    def test_orphan_removal_always_runs_inside_omarchy_update(self) -> None:
        config_text = (ROOT / "share" / "config.toml").read_text(encoding="utf-8")
        self.assertIn("omarchy-update-orphan-pkgs -y", config_text)
        if REF:
            self.assertIn("omarchy-update-orphan-pkgs -y", ref_text("bin/omarchy-update"))


class SnapshotAssumptionTests(unittest.TestCase):
    def test_omarchy_snapshot_create_is_omarchys_and_never_ours(self) -> None:
        self.assertEqual(snapshot.OMARCHY_SNAPSHOT, "omarchy-snapshot")
        self.assertEqual(snapshot.SNAPPER, "/usr/bin/snapper")
        self.assertEqual(str(snapshot.SNAPPER_CONFIG_DIR / snapshot.SNAPPER_CONFIG), "/etc/snapper/configs/root")
        self.assertEqual(str(snapshot.BOOT_STORE), "/var/lib/omarchy/boot")
        self.assertIn("install/config/snapper.sh", snapshot.CONFIGURE_HINT)
        if REF:
            text = ref_text("bin/omarchy-snapshot")
            for line in SNAPSHOT_SCRIPT_LINES:
                with self.subTest(line=line):
                    self.assertIn(line, text)
            self.assertTrue((REF / "install" / "config" / "snapper.sh").is_file())
            self.assertIn("/etc/snapper/configs/root", ref_text("install/config/snapper.sh"))
            backend = ref_text("bin/omarchy-boot-backend")
            self.assertIn("state=${OMARCHY_BOOT_STORE:-/var/lib/omarchy/boot}/state", backend)
            self.assertIn("/usr/lib/snapper/plugins/20-omarchy-boot", backend)

    def test_rollback_commands_exist_upstream(self) -> None:
        text = snapshot.rollback_instructions(7, backend="systemd-boot")
        self.assertIn("omarchy snapshot boot 7", text)
        self.assertIn("omarchy snapshot restore 7", text)
        self.assertIn("Limine boot menu", text)
        if REF:
            header = ref_text("bin/omarchy-snapshot").splitlines()[:6]
            self.assertTrue(any("boot <number>" in line and "restore <number>" in line for line in header))


class PreflightAssumptionTests(unittest.TestCase):
    def test_free_space_gate(self) -> None:
        self.assertEqual(preflight.FREE_SPACE_COMMAND, "omarchy-update-requires-free-space")
        if REF:
            text = ref_text("bin/omarchy-update-requires-free-space")
            for line in FREE_SPACE_LINES:
                with self.subTest(line=line):
                    self.assertIn(line, text)

    def test_update_lock_path(self) -> None:
        self.assertEqual(preflight.UPDATE_LOCK_NAME, "omarchy-update.lock")
        uid = os.geteuid()
        paths = [str(path) for path in preflight.update_lock_paths()]
        self.assertIn(f"/tmp/omarchy-{uid}/omarchy-update.lock", paths)
        self.assertIn(f"/run/user/{uid}/omarchy-update.lock", paths)
        if REF:
            text = ref_text("bin/omarchy-update-lock")
            for line in LOCK_LINES:
                with self.subTest(line=line):
                    self.assertIn(line, text)


class FirmwareAssumptionTests(unittest.TestCase):
    def test_firmware_binary_name(self) -> None:
        self.assertEqual(flow.FIRMWARE_COMMAND, "omarchy-update-firmware")
        if REF:
            self.assertTrue((REF / "bin" / "omarchy-update-firmware").is_file())
            self.assertIn("fwupdmgr", ref_text("bin/omarchy-update-firmware"))


class RebootAssumptionTests(unittest.TestCase):
    def test_reboot_check_matches_omarchy_update_restart(self) -> None:
        self.assertEqual(str(health.MODULES_DIR), "/usr/lib/modules")
        self.assertEqual(health.PACMAN, "/usr/bin/pacman")
        self.assertEqual(str(health.PROC_DIR), "/proc")
        self.assertTrue(str(health.reboot_required_flag()).endswith(".local/state/omarchy/reboot-required"))
        if REF:
            text = ref_text("bin/omarchy-update-restart")
            for line in RESTART_LINES:
                with self.subTest(line=line):
                    self.assertIn(line, text)


class HyprlandAssumptionTests(unittest.TestCase):
    def test_refresh_hyprland_overwrites_these_files_and_not_ours(self) -> None:
        self.assertNotIn("hypr/omarchy-safe-update.lua", REFRESH_HYPRLAND_FILES)
        install = (ROOT / "install.sh").read_text(encoding="utf-8")
        # The installer writes only its own file and never appends to hyprland.lua.
        self.assertIn('lua_rule="$hypr_dir/omarchy-safe-update.lua"', install)
        self.assertNotIn('>>"$lua', install)
        self.assertNotIn("omarchy-safe-update.conf", install)
        self.assertNotIn("windowrulev2", install)
        if REF:
            text = ref_text("bin/omarchy-refresh-hyprland")
            listed = tuple(re.findall(r"^omarchy-refresh-config (\S+)$", text, re.M))
            self.assertEqual(listed, REFRESH_HYPRLAND_FILES)
            self.assertIn('require("hypr.', ref_text("config/hypr/hyprland.lua"))


class TranscriptAssumptionTests(unittest.TestCase):
    def test_english_catalog_text_is_pinned(self) -> None:
        for key, value in updatelog.ENGLISH.items():
            with self.subTest(key=key):
                self.assertIsInstance(value, str)
        if REF:
            catalog = json.loads(ref_text("default/i18n/en/cli.json"))
            for key, value in updatelog.ENGLISH.items():
                with self.subTest(key=key):
                    self.assertEqual(catalog.get(key), value)
            text = ref_text("bin/omarchy-i18n")
            for line in I18N_LINES:
                with self.subTest(line=line):
                    self.assertIn(line, text)

    def test_untranslated_markers_are_printed_upstream(self) -> None:
        self.assertIn("unresolvable package conflicts detected", updatelog.LITERAL["conflict"])
        if REF:
            conflicted = ref_text("bin/omarchy-update-system-pkgs-when-conflicted")
            for marker in updatelog.LITERAL["conflict"]:
                with self.subTest(marker=marker):
                    self.assertIn(marker.rstrip("."), conflicted)
            # pacman's conflict error is parseable because it runs with LC_ALL=C.
            self.assertIn("LC_ALL=C omarchy-update-pacman -Syu --noconfirm", ref_text("bin/omarchy-update-system-pkgs"))
            update = ref_text("bin/omarchy-update")
            for marker in (*updatelog.LITERAL["mise_failed"], *updatelog.LITERAL["aur_failed"]):
                with self.subTest(marker=marker):
                    self.assertIn(f'"{marker}"', update)
            analyze = ref_text("bin/omarchy-update-analyze-logs")
            self.assertEqual(
                updatelog.LITERAL["boot_unverified"],
                (
                    "omarchy-boot-rebuild: pacman install hook failed",
                    "omarchy-boot-sync-initcpio: pacman hook failed",
                ),
            )
            self.assertEqual(updatelog.LITERAL["initramfs_warning"], ("Error: Initramfs generation may have failed.",))
            # analyze-logs only warns; it does not fail the update.
            self.assertNotIn("exit", analyze[analyze.index("Initramfs generation may have failed") :])
            # omarchy-snapshot exits 1 after a snapshot whose boot entry failed,
            # so omarchy update then also prints update.noSnapshot.
            snap = ref_text("bin/omarchy-snapshot")
            after = snap[snap.index("snapshot.bootEntryFailed") :]
            self.assertIn("exit 1", after.split("fi", 1)[0])
            self.assertLess(snap.index('number=$(sudo snapper -c "$config" create'), snap.index("snapshot.bootEntryFailed"))
            self.assertIn("^omarchy-boot-rebuild: pacman install hook failed", analyze)
            self.assertIn("Error: Initramfs generation may have failed.", analyze)
            self.assertIn("'^omarchy-boot-(rebuild: pacman install|sync-initcpio: pacman) hook failed'", update)

    def test_every_marker_matches_its_own_english_text(self) -> None:
        found = updatelog.markers()
        samples = {
            "mise_failed": updatelog.ENGLISH["update.miseFailed"].replace("%1", "'omarchy update mise'"),
            "aur_failed": updatelog.ENGLISH["update.aurFailed"].replace("%1", "'omarchy update aur pkgs'"),
            "aur_unavailable": updatelog.ENGLISH["update.aurUnavailable"],
            "snapshot_failed": updatelog.ENGLISH["update.noSnapshot"],
            "snapshot_ok": updatelog.ENGLISH["snapshot.bootSelectable"],
            "boot_unverified": updatelog.ENGLISH["update.bootUnverified"].replace("%1", "omarchy update"),
            "free_space": updatelog.ENGLISH["update.needsFreeSpace"].replace("%1", "10"),
            "already_running": updatelog.ENGLISH["update.alreadyRunning"],
            "snapshot_started": updatelog.ENGLISH["snapshot.create"],
        }
        for name, sample in samples.items():
            with self.subTest(name=name):
                if name in updatelog.WHOLE_LINE:
                    self.assertTrue(any(pattern.fullmatch(sample) for pattern in found[name]))
                else:
                    self.assertTrue(any(pattern.search(sample) for pattern in found[name]))
        for key in ("update.signingKeys", "update.systemPackages", "update.removingOrphans"):
            sample = updatelog.ENGLISH[key]
            with self.subTest(name="package_step", key=key):
                self.assertTrue(any(pattern.fullmatch(sample) for pattern in found["package_step"]))


if __name__ == "__main__":
    unittest.main()
