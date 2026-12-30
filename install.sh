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
APP_DIR="${XDG_DATA_HOME:-$HOME/.local/share}/applications"
DESKTOP_FILE="$APP_DIR/omarchy-safe-update.desktop"
ICON_DIR="${XDG_DATA_HOME:-$HOME/.local/share}/icons/hicolor/scalable/apps"
ICON_FILE="$ICON_DIR/omarchy-safe-update.svg"
MARKER="omarchy-safe-update"

plugin_enabled() {
  local listing
  listing="$(omarchy plugin list --json)" || return 1
  printf '%s' "$listing" | python3 -c '
import json, sys
plugin_id = sys.argv[1]
try:
    plugins = json.load(sys.stdin)
except json.JSONDecodeError:
    raise SystemExit(1)
for plugin in plugins:
    if plugin.get("id") == plugin_id and plugin.get("enabled"):
        raise SystemExit(0)
raise SystemExit(1)
' "io.github.il00k.safe-update"
}

rescan_plugins() {
  if command -v omarchy-shell >/dev/null 2>&1; then
    if ! omarchy-shell shell rescanPlugins; then
      echo "Could not rescan Omarchy shell plugins." >&2
      return 1
    fi
    return 0
  fi
  echo "omarchy-shell is not available, so the plugin registry was not rescanned." >&2
  return 1
}

enable_bar_widget() {
  local id="io.github.il00k.safe-update"
  local attempt output
  if ! command -v omarchy >/dev/null 2>&1; then
    echo "The bar widget was copied, but the omarchy command was not found, so it was not enabled." >&2
    echo "After Omarchy is available, run: omarchy-shell shell rescanPlugins && omarchy plugin enable $id" >&2
    return 1
  fi
  # A newly copied plugin is unknown until the shell registry is rescanned.
  rescan_plugins || true
  for attempt in 1 2 3 4 5 6; do
    if output="$(omarchy plugin enable "$id" 2>&1)"; then
      if plugin_enabled; then
        echo "Enabled the Safe Update bar widget."
        return 0
      fi
      echo "omarchy plugin enable succeeded, but $id is still disabled." >&2
    else
      echo "Could not enable the Safe Update bar widget (attempt $attempt): $output" >&2
    fi
    sleep 0.4
    rescan_plugins || true
  done
  echo "The Safe Update bar widget is installed but not enabled." >&2
  echo "Run: omarchy-shell shell rescanPlugins && omarchy plugin enable $id" >&2
  return 1
}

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

refuse_foreign "$DESKTOP_FILE"
refuse_foreign "$ICON_FILE"
mkdir -p -- "$APP_DIR" "$ICON_DIR"
# Replace a symlink itself. Do not write through it into another file.
if [[ -L $ICON_FILE ]]; then
  rm -f -- "$ICON_FILE"
fi
if [[ -L $DESKTOP_FILE ]]; then
  rm -f -- "$DESKTOP_FILE"
fi
cp -- "$ROOT/share/omarchy-safe-update.svg" "$ICON_FILE"
desktop_exec="$BIN"
desktop_exec="${desktop_exec//\\/\\\\}"
desktop_exec="${desktop_exec//\"/\\\"}"
cat >"$DESKTOP_FILE" <<EOF
[Desktop Entry]
Type=Application
Version=1.0
Name=Safe Update
GenericName=Omarchy update checker
Comment=Check for Omarchy updates and approve them yourself
Exec="$desktop_exec" window
Icon=$ICON_FILE
Terminal=false
Categories=System;
Keywords=omarchy;update;safe;
StartupNotify=false
X-Omarchy-Safe-Update=true
EOF
chmod 0644 -- "$DESKTOP_FILE" "$ICON_FILE"
if command -v update-desktop-database >/dev/null 2>&1; then
  update-desktop-database "$APP_DIR" >/dev/null 2>&1 || true
fi

refuse_unowned_rule() {
  local path="$1"
  if [[ -L $path ]]; then
    echo "Refusing to replace symlink $path because this installer does not own it." >&2
    return 1
  fi
  if [[ -e $path ]] && ! grep -q "Managed by omarchy-safe-update" "$path"; then
    echo "Refusing to overwrite $path because this installer does not own it." >&2
    return 1
  fi
}

hypr_config_target() {
  local path="$1"
  local target
  if [[ -L $path ]]; then
    target="$(readlink -f -- "$path" || true)"
    if [[ -z $target || ! -f $target || -L $target ]]; then
      echo "Could not follow $path to a regular Hyprland config file." >&2
      return 1
    fi
    printf '%s\n' "$target"
    return 0
  fi
  if [[ -f $path ]]; then
    printf '%s\n' "$path"
    return 0
  fi
  return 1
}

install_window_rule() {
  local hypr_dir="${XDG_CONFIG_HOME:-$HOME/.config}/hypr"
  local lua_rule="$hypr_dir/omarchy-safe-update.lua"
  local conf_rule="$hypr_dir/omarchy-safe-update.conf"
  local lua_main="$hypr_dir/hyprland.lua"
  local conf_main="$hypr_dir/hyprland.conf"
  local marker_begin="-- BEGIN omarchy-safe-update"
  local marker_end="-- END omarchy-safe-update"
  local lua_target=""
  local conf_target=""
  mkdir -p -- "$hypr_dir"
  refuse_unowned_rule "$lua_rule" || return 1
  refuse_unowned_rule "$conf_rule" || return 1
  cat >"$lua_rule" <<'EOF'
-- Managed by omarchy-safe-update. Do not edit; reinstall to restore.
-- Float and center the Safe Update status window.
o.window({ class = "^org.quickshell$", title = "^Omarchy Safe Update$" }, { float = true, center = true, size = { 560, 520 } })
EOF
  cat >"$conf_rule" <<'EOF'
# Managed by omarchy-safe-update. Do not edit; reinstall to restore.
windowrulev2 = float, class:^(org.quickshell)$, title:^(Omarchy Safe Update)$
windowrulev2 = center, class:^(org.quickshell)$, title:^(Omarchy Safe Update)$
windowrulev2 = size 560 520, class:^(org.quickshell)$, title:^(Omarchy Safe Update)$
EOF
  if [[ -e $lua_main || -L $lua_main ]]; then
    lua_target="$(hypr_config_target "$lua_main")" || return 1
    if ! grep -q 'require("hypr.omarchy-safe-update")' "$lua_target"; then
      printf '\n%s\nrequire("hypr.omarchy-safe-update")\n%s\n' "$marker_begin" "$marker_end" >>"$lua_target"
    fi
  elif [[ -e $conf_main || -L $conf_main ]]; then
    conf_target="$(hypr_config_target "$conf_main")" || return 1
    if ! grep -q 'omarchy-safe-update.conf' "$conf_target"; then
      printf '\n# BEGIN omarchy-safe-update\nsource = %s\n# END omarchy-safe-update\n' "$conf_rule" >>"$conf_target"
    fi
  fi
  if command -v hyprctl >/dev/null 2>&1; then
    hyprctl reload >/dev/null 2>&1 || true
  fi
  return 0
}

install_window_rule

widget_status=0
if [[ -d ${XDG_CONFIG_HOME:-$HOME/.config}/omarchy ]]; then
  refuse_foreign "$PLUGIN_DIR"
  mkdir -p -- "$(dirname "$PLUGIN_DIR")"
  rm -rf -- "$PLUGIN_DIR"
  mkdir -p -- "$PLUGIN_DIR"
  cp -a -- "$ROOT/plugin/." "$PLUGIN_DIR/"
  printf 'omarchy-safe-update\n' >"$PLUGIN_DIR/.osu-owned"
  if ! enable_bar_widget; then
    widget_status=1
  fi
fi

export PYTHONPATH="$PREFIX/lib${PYTHONPATH:+:$PYTHONPATH}"
OSU_SKIP_SYSTEMCTL="${OSU_SKIP_SYSTEMCTL:-0}" python3 -m osu.cli timer apply

if [[ $widget_status -ne 0 ]]; then
  echo "Installed the updater, but the bar widget was not enabled." >&2
  exit 1
fi

echo
echo "Installed omarchy-safe-update."
echo "Default mode is notify-only. Nothing is installed until you approve."
echo "Check status: omarchy-safe-update status"
echo "Optional download helper is NOT installed. See the README if you want it."
echo "If you use Waybar, add the snippet in $PREFIX/waybar/module.jsonc"
