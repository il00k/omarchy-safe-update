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
  if [[ -f $path ]] && grep -q "Managed by omarchy-safe-update" "$path"; then
    rm -f -- "$path"
  elif [[ -e $path ]]; then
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

if [[ -d $PLUGIN_DIR && -f $PLUGIN_DIR/.osu-owned ]]; then
  if command -v omarchy >/dev/null 2>&1; then
    omarchy plugin disable io.github.il00k.safe-update >/dev/null 2>&1 || true
    omarchy plugin remove io.github.il00k.safe-update --yes >/dev/null 2>&1 || rm -rf -- "$PLUGIN_DIR"
  else
    rm -rf -- "$PLUGIN_DIR"
  fi
elif [[ -e $PLUGIN_DIR ]]; then
  LEFTOVER+=("$PLUGIN_DIR")
fi

if [[ -f $DESKTOP_FILE ]] && grep -q "X-Omarchy-Safe-Update=true" "$DESKTOP_FILE"; then
  rm -f -- "$DESKTOP_FILE"
  if command -v update-desktop-database >/dev/null 2>&1; then
    update-desktop-database "$(dirname "$DESKTOP_FILE")" >/dev/null 2>&1 || true
  fi
elif [[ -e $DESKTOP_FILE ]]; then
  LEFTOVER+=("$DESKTOP_FILE")
fi

if [[ -f $ICON_FILE ]] && grep -q "Omarchy Safe Update" "$ICON_FILE"; then
  rm -f -- "$ICON_FILE"
elif [[ -e $ICON_FILE ]]; then
  LEFTOVER+=("$ICON_FILE")
fi

HYPR_DIR="${XDG_CONFIG_HOME:-$HOME/.config}/hypr"
LUA_RULE="$HYPR_DIR/omarchy-safe-update.lua"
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
remove_marked_block() {
  local path="$1"
  local begin="$2"
  local end="$3"
  local target
  target="$(hypr_config_target "$path")" || return 0
  if grep -q -- "$begin" "$target"; then
    python3 - "$target" "$begin" "$end" <<'PY'
import pathlib, sys
path = pathlib.Path(sys.argv[1])
begin, end = sys.argv[2], sys.argv[3]
lines = path.read_text(encoding="utf-8").splitlines(keepends=True)
starts = [i for i, line in enumerate(lines) if line.strip() == begin]
if not starts:
    raise SystemExit(0)
start = starts[0]
end_at = next((i for i in range(start + 1, len(lines)) if lines[i].strip() == end), None)
if end_at is None:
    # Keep later config lines. Drop only this app's begin marker and require/source line.
    kept = []
    for index, line in enumerate(lines):
        stripped = line.strip()
        if stripped == begin:
            continue
        if stripped == 'require("hypr.omarchy-safe-update")' or stripped.startswith("source = ") and stripped.endswith("omarchy-safe-update.conf"):
            continue
        kept.append(line)
    path.write_text("".join(kept), encoding="utf-8")
    raise SystemExit(0)
kept = lines[:start] + lines[end_at + 1 :]
path.write_text("".join(kept), encoding="utf-8")
PY
  fi
}
remove_marked_block "$HYPR_DIR/hyprland.lua" "-- BEGIN omarchy-safe-update" "-- END omarchy-safe-update"
remove_marked_block "$HYPR_DIR/hyprland.conf" "# BEGIN omarchy-safe-update" "# END omarchy-safe-update"
if [[ -f $LUA_RULE ]] && grep -q "Managed by omarchy-safe-update" "$LUA_RULE"; then
  rm -f -- "$LUA_RULE"
elif [[ -e $LUA_RULE ]]; then
  LEFTOVER+=("$LUA_RULE")
fi
if [[ -f $CONF_RULE ]] && grep -q "Managed by omarchy-safe-update" "$CONF_RULE"; then
  rm -f -- "$CONF_RULE"
elif [[ -e $CONF_RULE ]]; then
  LEFTOVER+=("$CONF_RULE")
fi
if command -v hyprctl >/dev/null 2>&1; then
  hyprctl reload >/dev/null 2>&1 || true
fi

if [[ -d $PREFIX && -f $PREFIX/.osu-owned ]]; then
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
