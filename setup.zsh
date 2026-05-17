#!/bin/zsh
set -euo pipefail

project_dir="${0:A:h}"
cd "${project_dir}"

echo "Setting up Transcribe Studio in ${project_dir}"

if ! command -v python3 >/dev/null 2>&1; then
  echo "python3 is required. Install Python 3.10+ and rerun this script." >&2
  exit 1
fi

if [[ -d .venv && ! -x .venv/bin/python ]]; then
  echo "Existing .venv is broken; recreating it."
  rm -rf .venv
fi

python3 -m venv .venv
".venv/bin/python" -m pip install --upgrade pip
".venv/bin/python" -m pip install -r requirements.txt

if ! command -v ffmpeg >/dev/null 2>&1 || ! command -v ffprobe >/dev/null 2>&1; then
  if command -v brew >/dev/null 2>&1; then
    echo
    echo "ffmpeg/ffprobe are missing."
    read "answer?Install ffmpeg with Homebrew now? [y/N] "
    if [[ "${answer:l}" == "y" || "${answer:l}" == "yes" ]]; then
      brew install ffmpeg
    else
      echo "Install ffmpeg later with: brew install ffmpeg"
    fi
  else
    echo "ffmpeg/ffprobe are missing. Install ffmpeg before transcribing media." >&2
  fi
fi

chmod +x \
  "Set Groq Key.command" \
  "Start Transcribe Studio.command" \
  install_auto_update.zsh \
  install_autostart.zsh \
  set_groq_key.zsh \
  transcribe-video \
  uninstall_autostart.zsh \
  update_transcribe_stack.zsh

mkdir -p "${HOME}/.local/bin"
cli_path="${HOME}/.local/bin/transcribe-video"
if [[ -L "${cli_path}" || ! -e "${cli_path}" ]]; then
  ln -sf "${project_dir}/transcribe-video" "${cli_path}"
  echo "Installed CLI symlink: ${HOME}/.local/bin/transcribe-video"
else
  echo
  echo "${cli_path} already exists and is not a symlink."
  read "answer?Replace it with a symlink to this checkout? [y/N] "
  if [[ "${answer:l}" == "y" || "${answer:l}" == "yes" ]]; then
    rm -f "${cli_path}"
    ln -s "${project_dir}/transcribe-video" "${cli_path}"
    echo "Installed CLI symlink: ${cli_path}"
  else
    echo "Skipped CLI install."
  fi
fi

echo
echo "Setup complete."
echo "Next: run ./set_groq_key.zsh or double-click Set Groq Key.command."
echo "Then start the web app with: .venv/bin/python web_app.py"
