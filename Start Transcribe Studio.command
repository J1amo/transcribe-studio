#!/bin/zsh
cd "${0:A:h}" || exit 1
source ~/.zshrc 2>/dev/null || true
echo "Starting Transcribe Studio on http://127.0.0.1:8787"
echo "Press Control-C to stop the server."
echo
.venv/bin/python web_app.py
