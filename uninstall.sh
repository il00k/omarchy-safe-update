#!/usr/bin/env bash
# Remove user files, timers, plugin, and the optional helper when possible.
set -euo pipefail

if [[ ${EUID} -eq 0 ]]; then
  echo "Run ./uninstall.sh as your normal user, not as root." >&2
  exit 1
fi

PREFIX="${XDG_DATA_HOME:-$HOME/.local/share}/omarchy-safe-update"
BIN="$HOME/.local/bin/omarchy-safe-update"
CONFIG_DIR="${XDG_CONFIG_HOME:-$HOME/.config}/omarchy-safe-update"
STATE_DIR="${XDG_STATE_HOME:-$HOME/.local/state}/omarchy-safe-update"
CACHE_DIR="${XDG_CACHE_HOME:-$HOME/.cache}/omarchy-safe-update"
PLUGIN_DIR="${XDG_CONFIG_HOME:-$HOME/.config}/omarchy/plugins/io.github.il00k.safe-update"
DESKTOP_FILE="${XDG_DATA_HOME:-$HOME/.local/share}/applications/omarchy-safe-update.desktop"
ICON_FILE="${XDG_DATA_HOME:-$HOME/.local/share}/icons/hicolor/scalable/apps/omarchy-safe-update.svg"
UNIT_DIR="${XDG_CONFIG_HOME:-$HOME/.config}/systemd/user"
HELPER="/usr/local/libexec/omarchy-safe-update-download"
SUDOERS="/etc/sudoers.d/omarchy-safe-update-download"
LEFTOVER=()

disable_timer() {
  local name="$1"
  if command -v systemctl >/dev/null 2>&1; then
    systemctl --user disable --now "$name" >/dev/null 2>&1 || true
  fi
}

disable_timer omarchy-safe-update.timer
disable_timer omarchy-safe-update-retry.timer

for unit in omarchy-safe-update.service omarchy-safe-update.timer \
  omarchy-safe-update-retry.service omarchy-safe-update-retry.timer; do
  path="$UNIT_DIR/$unit"
  if [[ -f $path && ! -L $path ]] && grep -q "Managed by omarchy-safe-update" "$path"; then
    rm -f -- "$path"
  elif [[ -e $path || -L $path ]]; then
    LEFTOVER+=("$path (not owned by this app)")
  fi
done

if command -v systemctl >/dev/null 2>&1; then
  systemctl --user daemon-reload >/dev/null 2>&1 || true
fi

if [[ -L $BIN && $(readlink -- "$BIN") == "$PREFIX/omarchy-safe-update" ]]; then
  rm -f -- "$BIN"
elif [[ -e $BIN ]]; then
  LEFTOVER+=("$BIN")
fi

if [[ -d $PLUGIN_DIR && ! -L $PLUGIN_DIR && -f $PLUGIN_DIR/.osu-owned && ! -L $PLUGIN_DIR/.osu-owned ]]; then
  if command -v omarchy >/dev/null 2>&1; then
    omarchy plugin disable io.github.il00k.safe-update >/dev/null 2>&1 || true
    omarchy plugin remove io.github.il00k.safe-update --yes >/dev/null 2>&1 || rm -rf -- "$PLUGIN_DIR"
  else
    rm -rf -- "$PLUGIN_DIR"
  fi
elif [[ -e $PLUGIN_DIR || -L $PLUGIN_DIR ]]; then
  LEFTOVER+=("$PLUGIN_DIR")
fi

if [[ -f $DESKTOP_FILE && ! -L $DESKTOP_FILE ]] && grep -q "X-Omarchy-Safe-Update=true" "$DESKTOP_FILE"; then
  rm -f -- "$DESKTOP_FILE"
  if command -v update-desktop-database >/dev/null 2>&1; then
    update-desktop-database "$(dirname "$DESKTOP_FILE")" >/dev/null 2>&1 || true
  fi
elif [[ -e $DESKTOP_FILE || -L $DESKTOP_FILE ]]; then
  LEFTOVER+=("$DESKTOP_FILE")
fi

if [[ -f $ICON_FILE && ! -L $ICON_FILE ]] && grep -q "Omarchy Safe Update" "$ICON_FILE"; then
  rm -f -- "$ICON_FILE"
elif [[ -e $ICON_FILE || -L $ICON_FILE ]]; then
  LEFTOVER+=("$ICON_FILE")
fi

HYPR_DIR="${XDG_CONFIG_HOME:-$HOME/.config}/hypr"
LUA_RULE="$HYPR_DIR/omarchy-safe-update.lua"
# Written by earlier versions only.
CONF_RULE="$HYPR_DIR/omarchy-safe-update.conf"
hypr_config_target() {
  local path="$1"
  local target
  if [[ -L $path ]]; then
    target="$(readlink -f -- "$path" || true)"
    if [[ -n $target && -f $target && ! -L $target ]]; then
      printf '%s\n' "$target"
      return 0
    fi
    return 1
  fi
  if [[ -f $path ]]; then
    printf '%s\n' "$path"
    return 0
  fi
  return 1
}
# Earlier versions appended a marked block to hyprland.lua (or hyprland.conf).
# This version only asks you to add the require line yourself. Once the rule
# file is gone that line would make Hyprland's config fail, so the legacy
# block is always removed, and a bare require/source line only when the rule
# file it loads belonged to this app (or is already gone).
owned_or_absent() {
  local path="$1"
  [[ ! -e $path && ! -L $path ]] && return 0
  [[ -f $path && ! -L $path ]] && grep -q "Managed by omarchy-safe-update" "$path"
}
remove_marked_block() {
  local path="$1"
  local begin="$2"
  local end="$3"
  local strip_bare="$4"
  local target
  target="$(hypr_config_target "$path")" || return 0
  if grep -qF -- "omarchy-safe-update" "$target"; then
    python3 - "$target" "$begin" "$end" "$strip_bare" <<'PY'
import os, pathlib, re, stat, sys, tempfile
path = pathlib.Path(sys.argv[1])
begin, end, strip_bare = sys.argv[2], sys.argv[3], sys.argv[4] == "1"
original = path.read_text(encoding="utf-8")
lines = original.splitlines(keepends=True)
# require("hypr.omarchy-safe-update"), single quotes, no parentheses, a
# trailing ; or -- comment. A commented-out line is left alone.
REQUIRE = re.compile(r"""^require\s*\(?\s*(["'])hypr\.omarchy-safe-update\1\s*\)?\s*;?\s*(--.*)?$""")
SOURCE = re.compile(r"^source\s*=\s*\S*omarchy-safe-update\.conf\s*(#.*)?$")


def ours(stripped):
    return bool(REQUIRE.match(stripped) or SOURCE.match(stripped))


starts = [i for i, line in enumerate(lines) if line.strip() == begin]
if starts:
    start = starts[0]
    end_at = next((i for i in range(start + 1, len(lines)) if lines[i].strip() == end), None)
    if end_at is not None:
        lines = lines[:start] + lines[end_at + 1 :]
    else:
        # No end marker: drop only the begin marker and this app's own line after it.
        kept, after = [], False
        for line in lines:
            stripped = line.strip()
            if stripped == begin:
                after = True
                continue
            if after and ours(stripped):
                after = False
                continue
            kept.append(line)
        lines = kept
if strip_bare:
    lines = [line for line in lines if not ours(line.strip())]
updated = "".join(lines)
if updated == original:
    sys.exit(0)
# Write beside the file and rename over it, so Hyprland never reads a
# half-written config and the file keeps its mode.
mode = stat.S_IMODE(path.stat().st_mode)
fd, tmp = tempfile.mkstemp(prefix=".osu-uninstall-", dir=str(path.parent))
try:
    with os.fdopen(fd, "w", encoding="utf-8") as handle:
        handle.write(updated)
        handle.flush()
        os.fsync(handle.fileno())
    os.chmod(tmp, mode)
    os.replace(tmp, path)
except BaseException:
    try:
        os.unlink(tmp)
    except OSError:
        pass
    raise
PY
  fi
}
lua_strip=0
owned_or_absent "$LUA_RULE" && lua_strip=1
conf_strip=0
owned_or_absent "$CONF_RULE" && conf_strip=1
remove_marked_block "$HYPR_DIR/hyprland.lua" "-- BEGIN omarchy-safe-update" "-- END omarchy-safe-update" "$lua_strip"
remove_marked_block "$HYPR_DIR/hyprland.conf" "# BEGIN omarchy-safe-update" "# END omarchy-safe-update" "$conf_strip"
if [[ -f $LUA_RULE && ! -L $LUA_RULE ]] && grep -q "Managed by omarchy-safe-update" "$LUA_RULE"; then
  rm -f -- "$LUA_RULE"
elif [[ -e $LUA_RULE || -L $LUA_RULE ]]; then
  LEFTOVER+=("$LUA_RULE")
fi
if [[ -f $CONF_RULE && ! -L $CONF_RULE ]] && grep -q "Managed by omarchy-safe-update" "$CONF_RULE"; then
  rm -f -- "$CONF_RULE"
elif [[ -e $CONF_RULE || -L $CONF_RULE ]]; then
  LEFTOVER+=("$CONF_RULE")
fi
if command -v hyprctl >/dev/null 2>&1; then
  hyprctl reload >/dev/null 2>&1 || true
fi

if [[ -d $PREFIX && ! -L $PREFIX && -f $PREFIX/.osu-owned && ! -L $PREFIX/.osu-owned ]]; then
  rm -rf -- "$PREFIX"
fi

if [[ -e $HELPER ]]; then
  if /usr/bin/sudo -n rm -f -- "$HELPER" 2>/dev/null; then
    :
  else
    LEFTOVER+=("optional helper $HELPER — remove with: sudo rm -f $HELPER")
  fi
fi

if [[ -e $SUDOERS ]]; then
  if /usr/bin/sudo -n rm -f -- "$SUDOERS" 2>/dev/null; then
    :
  else
    LEFTOVER+=("sudoers file $SUDOERS — remove with: sudo rm -f $SUDOERS")
  fi
fi

echo "Removed omarchy-safe-update timers, program files, and the bar plugin when they belonged to this app."
echo "Kept your config in $CONFIG_DIR, history in $STATE_DIR, and cache in $CACHE_DIR."
echo "Delete those folders if you want a full wipe."
if ((${#LEFTOVER[@]})); then
  echo
  echo "Left behind:"
  for item in "${LEFTOVER[@]}"; do
    echo "  - $item"
  done
fi
