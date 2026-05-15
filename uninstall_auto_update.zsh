#!/bin/zsh
set -euo pipefail

label="com.transcribe-studio.yt-dlp-update"
plist_path="${HOME}/Library/LaunchAgents/${label}.plist"

if [[ -f "${plist_path}" ]]; then
  launchctl unload "${plist_path}" 2>/dev/null || true
  rm -f "${plist_path}"
  echo "Removed ${label}."
else
  echo "No auto-update LaunchAgent found at ${plist_path}."
fi
