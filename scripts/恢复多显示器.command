#!/bin/zsh
BASE="${MAC_DISPLAY_SHORTCUT_HOME:-$HOME/Library/Application Support/MacDisplayShortcuts}"
if [[ ! -x /usr/bin/python3 || ! -x "$BASE/display_mode_helper" || ! -r "$BASE/display_shortcuts.py" ]]; then
  print -u2 "缺少显示器切换组件，请先运行 install.zsh 安装（目录：$BASE）。"
  exit 1
fi
RESULT=$(/usr/bin/python3 "$BASE/display_shortcuts.py" restore 2>&1)
CODE=$?
print -r -- "$RESULT"
{ /bin/date '+%Y-%m-%d %H:%M:%S %z restore'; print -r -- "$RESULT"; } >> "$BASE/display_shortcuts.log"
if (( CODE == 0 )); then
  /usr/bin/osascript - "$RESULT" '恢复多显示器' <<'APPLESCRIPT'
on run argv
  display notification (item 1 of argv) with title (item 2 of argv)
end run
APPLESCRIPT
else
  /usr/bin/osascript - "$RESULT" <<'APPLESCRIPT'
on run argv
  display dialog (item 1 of argv) buttons {"好"} default button "好" with icon caution
end run
APPLESCRIPT
fi
exit "$CODE"
