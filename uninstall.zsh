#!/bin/zsh
set -euo pipefail

INSTALL_DIR="${MAC_DISPLAY_SHORTCUT_HOME:-$HOME/Library/Application Support/MacDisplayShortcuts}"
DESKTOP_DIR="${DESKTOP_SHORTCUT_DIR:-$HOME/Desktop}"
PURGE_STATE=0

if [[ "${1:-}" == "--purge" ]]; then
  PURGE_STATE=1
fi

rm -f "$DESKTOP_DIR/仅主显示器.command" \
      "$DESKTOP_DIR/恢复多显示器.command" \
      "$DESKTOP_DIR/切换多显示器.command"

rm -f "$INSTALL_DIR/display_mode_helper" \
      "$INSTALL_DIR/display_mode_helper.c" \
      "$INSTALL_DIR/display_shortcuts.py" \
      "$INSTALL_DIR/display_shortcuts.lock"

if (( PURGE_STATE == 1 )); then
  rm -rf "$INSTALL_DIR"
  print "Removed shortcuts, binaries, and saved display profile ($INSTALL_DIR)."
else
  print "Removed Desktop shortcuts and binaries. Saved profile/logs preserved in: $INSTALL_DIR"
  print "(Run ./uninstall.zsh --purge to remove saved profile and logs as well.)"
fi
