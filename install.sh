#!/usr/bin/env bash
# User-level installer. No root, no downloads, no third-party packages, no telemetry.
set -euo pipefail

if [[ ${EUID} -eq 0 ]]; then
  echo "Run ./install.sh as your normal user, not as root." >&2
  exit 1
fi

ROOT="$(cd -P "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PREFIX="${XDG_DATA_HOME:-$HOME/.local/share}/omarchy-safe-update"
BIN_DIR="$HOME/.local/bin"
BIN="$BIN_DIR/omarchy-safe-update"
CONFIG_DIR="${XDG_CONFIG_HOME:-$HOME/.config}/omarchy-safe-update"
STATE_DIR="${XDG_STATE_HOME:-$HOME/.local/state}/omarchy-safe-update"
PLUGIN_DIR="${XDG_CONFIG_HOME:-$HOME/.config}/omarchy/plugins/io.github.il00k.safe-update"
MARKER="omarchy-safe-update"

refuse_foreign() {
  local path="$1"
  if [[ -e $path || -L $path ]]; then
    if [[ -L $path ]]; then
      local target
      target="$(readlink -- "$path" || true)"
      if [[ $target == "$PREFIX/"* || $target == "$PREFIX" ]]; then
        return 0
      fi
    fi
    if [[ -f $path ]] && grep -q "$MARKER" "$path" 2>/dev/null; then
      return 0
    fi
    if [[ -d $path && -f $path/.osu-owned ]]; then
      return 0
    fi
    echo "Refusing to overwrite $path because this installer does not own it." >&2
    exit 1
  fi
}

mkdir -p -- "$PREFIX" "$BIN_DIR" "$CONFIG_DIR" "$STATE_DIR"
chmod 0700 -- "$CONFIG_DIR" "$STATE_DIR"

refuse_foreign "$BIN"
if [[ -e $PREFIX && ! -f $PREFIX/.osu-owned ]]; then
  # Allow a first install into an empty or previously owned tree.
  if [[ -n $(ls -A "$PREFIX" 2>/dev/null || true) && ! -f $PREFIX/.osu-owned ]]; then
    echo "Refusing to overwrite $PREFIX because this installer does not own it." >&2
    exit 1
  fi
fi

rm -rf -- "${PREFIX:?}/lib" "${PREFIX:?}/helpers" "${PREFIX:?}/plugin" "${PREFIX:?}/waybar" "${PREFIX:?}/share"
mkdir -p -- "$PREFIX/lib" "$PREFIX/helpers" "$PREFIX/plugin" "$PREFIX/waybar" "$PREFIX/share"
cp -a -- "$ROOT/lib/osu" "$PREFIX/lib/"
cp -a -- "$ROOT/helpers/omarchy-safe-update-download" "$PREFIX/helpers/"
cp -a -- "$ROOT/plugin/." "$PREFIX/plugin/"
cp -a -- "$ROOT/waybar/." "$PREFIX/waybar/"
cp -a -- "$ROOT/share/." "$PREFIX/share/"
install -m 0755 -- "$ROOT/bin/omarchy-safe-update" "$PREFIX/omarchy-safe-update"
printf 'omarchy-safe-update\n' >"$PREFIX/.osu-owned"

if [[ -L $BIN ]]; then
  rm -f -- "$BIN"
elif [[ -e $BIN ]]; then
  echo "Refusing to overwrite $BIN because this installer does not own it." >&2
  exit 1
fi
ln -s -- "$PREFIX/omarchy-safe-update" "$BIN"

if [[ ! -f $CONFIG_DIR/config.toml ]]; then
  cp -- "$ROOT/share/config.toml" "$CONFIG_DIR/config.toml"
  chmod 0600 -- "$CONFIG_DIR/config.toml"
fi

if [[ -d ${XDG_CONFIG_HOME:-$HOME/.config}/omarchy ]]; then
  refuse_foreign "$PLUGIN_DIR"
  mkdir -p -- "$(dirname "$PLUGIN_DIR")"
  rm -rf -- "$PLUGIN_DIR"
  mkdir -p -- "$PLUGIN_DIR"
  cp -a -- "$ROOT/plugin/." "$PLUGIN_DIR/"
  printf 'omarchy-safe-update\n' >"$PLUGIN_DIR/.osu-owned"
  if command -v omarchy >/dev/null 2>&1; then
    omarchy plugin enable io.github.il00k.safe-update >/dev/null 2>&1 || true
  fi
fi

export PYTHONPATH="$PREFIX/lib${PYTHONPATH:+:$PYTHONPATH}"
OSU_SKIP_SYSTEMCTL="${OSU_SKIP_SYSTEMCTL:-0}" python3 -m osu.cli timer apply

echo
echo "Installed omarchy-safe-update."
echo "Default mode is notify-only. Nothing is installed until you approve."
echo "Check status: omarchy-safe-update status"
echo "Optional download helper is NOT installed. See the README if you want it."
echo "If you use Waybar, add the snippet in $PREFIX/waybar/module.jsonc"
