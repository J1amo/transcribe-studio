#!/bin/zsh
set -euo pipefail

project_dir="${TRANSCRIBE_STUDIO_HOME:-${0:A:h}}"
log_dir="${project_dir}/logs"
log_file="${log_dir}/auto-update.log"

mkdir -p "${log_dir}"
cd "${project_dir}"

{
  echo "=== $(date '+%Y-%m-%d %H:%M:%S %Z') ==="
  echo "Updating yt-dlp and YouTube challenge solver dependencies..."
  ".venv/bin/python" -m pip install --upgrade "yt-dlp[default]"
  echo "Current yt-dlp version:"
  ".venv/bin/python" -m yt_dlp --version
  echo "Done."
  echo
} >> "${log_file}" 2>&1
