#!/bin/zsh
set -euo pipefail

project_dir="${0:A:h}"
label="com.transcribe-studio.yt-dlp-update"
agents_dir="${HOME}/Library/LaunchAgents"
plist_path="${agents_dir}/${label}.plist"

mkdir -p "${agents_dir}" "${project_dir}/logs"

cat > "${plist_path}" <<EOF
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
  <key>Label</key>
  <string>${label}</string>
  <key>ProgramArguments</key>
  <array>
    <string>/bin/zsh</string>
    <string>${project_dir}/update_transcribe_stack.zsh</string>
  </array>
  <key>StartCalendarInterval</key>
  <dict>
    <key>Weekday</key>
    <integer>6</integer>
    <key>Hour</key>
    <integer>9</integer>
    <key>Minute</key>
    <integer>0</integer>
  </dict>
  <key>RunAtLoad</key>
  <false/>
  <key>StandardOutPath</key>
  <string>${project_dir}/logs/launchd.out.log</string>
  <key>StandardErrorPath</key>
  <string>${project_dir}/logs/launchd.err.log</string>
  <key>WorkingDirectory</key>
  <string>${project_dir}</string>
</dict>
</plist>
EOF

plutil -lint "${plist_path}"
launchctl unload "${plist_path}" 2>/dev/null || true
launchctl load "${plist_path}"

echo "Installed weekly updater: ${label}"
echo "Schedule: Saturdays at 09:00 local time"
echo "Log: ${project_dir}/logs/auto-update.log"
