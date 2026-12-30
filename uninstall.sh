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

if [[ -d $PREFIX && -f $PREFIX/.osu-owned ]]; then
  rm -rf -- "$PREFIX"
fi

if [[ -e $HELPER ]]; then
  if sudo -n rm -f -- "$HELPER" 2>/dev/null; then
    :
  else
    LEFTOVER+=("optional helper $HELPER — remove with: sudo rm -f $HELPER")
  fi
fi

if [[ -e $SUDOERS ]]; then
  LEFTOVER+=("sudoers file $SUDOERS — remove with: sudo rm -f $SUDOERS")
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
