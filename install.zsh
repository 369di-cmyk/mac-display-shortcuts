#!/bin/zsh
set -euo pipefail

ROOT_DIR="${0:A:h}"
INSTALL_DIR="${MAC_DISPLAY_SHORTCUT_HOME:-$HOME/Library/Application Support/MacDisplayShortcuts}"
DESKTOP_DIR="${DESKTOP_SHORTCUT_DIR:-$HOME/Desktop}"
INSTALL_DESKTOP=1
INSTALL_TOGGLE=0

while (( $# > 0 )); do
  case "$1" in
    --no-desktop)
      INSTALL_DESKTOP=0
      shift
      ;;
    --with-toggle)
      INSTALL_TOGGLE=1
      shift
      ;;
    --desktop-dir)
      DESKTOP_DIR="$2"
      shift 2
      ;;
    --install-dir)
      INSTALL_DIR="$2"
      shift 2
      ;;
    -h|--help)
      cat <<'EOF'
Usage: ./install.zsh [options]

Options:
  --no-desktop          Do not copy .command shortcuts to ~/Desktop
  --with-toggle         Also copy 切换多显示器.command to ~/Desktop
  --desktop-dir <dir>   Target folder for .command shortcuts (default: ~/Desktop)
  --install-dir <dir>   Runtime install directory (default: ~/Library/Application Support/MacDisplayShortcuts)
EOF
      exit 0
      ;;
    *)
      print -u2 "Unknown option: $1"
      exit 1
      ;;
  esac
done

if ! command -v clang >/dev/null 2>&1; then
  print -u2 "Error: clang not found. Install Xcode Command Line Tools first: xcode-select --install"
  exit 1
fi

mkdir -p "$INSTALL_DIR"

print "==> Compiling native display_mode_helper..."
clang -O2 -Wall -Wextra -Werror \
  "$ROOT_DIR/src/display_mode_helper.c" \
  -framework ApplicationServices \
  -framework CoreFoundation \
  -lobjc \
  -o "$INSTALL_DIR/display_mode_helper"

chmod 755 "$INSTALL_DIR/display_mode_helper"
cp "$ROOT_DIR/src/display_mode_helper.c" "$INSTALL_DIR/display_mode_helper.c"
cp "$ROOT_DIR/src/display_shortcuts.py" "$INSTALL_DIR/display_shortcuts.py"
chmod 755 "$INSTALL_DIR/display_shortcuts.py"

if (( INSTALL_DESKTOP == 1 )); then
  mkdir -p "$DESKTOP_DIR"
  cp "$ROOT_DIR/scripts/仅主显示器.command" "$DESKTOP_DIR/仅主显示器.command"
  cp "$ROOT_DIR/scripts/恢复多显示器.command" "$DESKTOP_DIR/恢复多显示器.command"
  chmod 755 "$DESKTOP_DIR/仅主显示器.command" "$DESKTOP_DIR/恢复多显示器.command"

  # Remove legacy hardcoded 3-display shortcut if present so Desktop doesn't have stale duplicate.
  if [[ -f "$DESKTOP_DIR/恢复三显示器.command" ]]; then
    rm -f "$DESKTOP_DIR/恢复三显示器.command"
    print "==> Upgraded legacy 恢复三显示器.command -> 恢复多显示器.command"
  fi

  if (( INSTALL_TOGGLE == 1 )); then
    cp "$ROOT_DIR/scripts/切换多显示器.command" "$DESKTOP_DIR/切换多显示器.command"
    chmod 755 "$DESKTOP_DIR/切换多显示器.command"
  fi
  print "==> Installed Desktop shortcuts to: $DESKTOP_DIR"
fi

# Capture initial multi-display layout if 2+ displays are currently online and no profile exists yet.
if [[ ! -f "$INSTALL_DIR/profile.json" ]]; then
  if /usr/bin/python3 "$INSTALL_DIR/display_shortcuts.py" save >/dev/null 2>&1; then
    print "==> Captured current multi-display layout into: $INSTALL_DIR/profile.json"
  else
    print "==> Note: Initial multi-display profile will be captured automatically when 2+ displays are online."
  fi
fi

print "==> Installation complete!"
/usr/bin/python3 "$INSTALL_DIR/display_shortcuts.py" status || true
