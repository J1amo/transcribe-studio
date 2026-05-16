#!/bin/zsh
set -euo pipefail

PROJECT_DIR="${0:A:h}"
PLIST="$HOME/Library/LaunchAgents/com.transcribe-studio.web.plist"
LOG_DIR="$PROJECT_DIR/logs"
PYTHON="$PROJECT_DIR/.venv/bin/python"
APP="$PROJECT_DIR/web_app.py"
USER_ID="$(id -u)"

if [[ ! -x "$PYTHON" ]]; then
  echo "Missing virtualenv Python: $PYTHON"
  echo "Run ./setup.zsh first."
  exit 1
fi

if [[ ! -f "$APP" ]]; then
  echo "Missing web app: $APP"
  exit 1
fi

mkdir -p "$HOME/Library/LaunchAgents" "$LOG_DIR"

launchctl bootout "gui/$USER_ID" "$PLIST" >/dev/null 2>&1 || true

cat > "$PLIST" <<PLIST
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
  <key>Label</key>
  <string>com.transcribe-studio.web</string>

  <key>ProgramArguments</key>
  <array>
    <string>$PYTHON</string>
    <string>$APP</string>
  </array>

  <key>WorkingDirectory</key>
  <string>$PROJECT_DIR</string>

  <key>EnvironmentVariables</key>
  <dict>
    <key>PATH</key>
    <string>/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin:/usr/sbin:/sbin</string>
    <key>PYTHONUNBUFFERED</key>
    <string>1</string>
  </dict>

  <key>RunAtLoad</key>
  <true/>

  <key>KeepAlive</key>
  <dict>
    <key>SuccessfulExit</key>
    <false/>
  </dict>

  <key>ThrottleInterval</key>
  <integer>10</integer>

  <key>StandardOutPath</key>
  <string>$LOG_DIR/web-autostart.log</string>

  <key>StandardErrorPath</key>
  <string>$LOG_DIR/web-autostart.err.log</string>
</dict>
</plist>
PLIST

chmod 644 "$PLIST"
plutil -lint "$PLIST"
launchctl bootstrap "gui/$USER_ID" "$PLIST"
launchctl enable "gui/$USER_ID/com.transcribe-studio.web"

echo "Transcribe Studio will now start automatically when you log in."
echo "URL: http://127.0.0.1:8787"
