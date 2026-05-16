#!/bin/zsh
set -euo pipefail

PLIST="$HOME/Library/LaunchAgents/com.transcribe-studio.web.plist"
USER_ID="$(id -u)"

launchctl bootout "gui/$USER_ID" "$PLIST" >/dev/null 2>&1 || true
rm -f "$PLIST"

echo "Transcribe Studio autostart has been removed."
