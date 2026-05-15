#!/bin/zsh
set -euo pipefail

service="groq_api_key"
account="${USER}"
zshrc="${HOME}/.zshrc"
start_marker="# >>> hybrid-transcribe env >>>"
end_marker="# <<< hybrid-transcribe env <<<"

print "This will store your Groq API key in macOS Keychain and add loader lines to ${zshrc}."
printf "Groq API key: "
stty -echo
IFS= read -r key
stty echo
print

if [[ -z "${key}" ]]; then
  print "No key entered; nothing changed." >&2
  exit 1
fi

security add-generic-password -a "${account}" -s "${service}" -w "${key}" -U >/dev/null
unset key

mkdir -p "$(dirname "${zshrc}")"
touch "${zshrc}"

tmpfile="$(mktemp)"
awk -v start="${start_marker}" -v end="${end_marker}" '
  $0 == start { skip = 1; next }
  $0 == end { skip = 0; next }
  skip != 1 { print }
' "${zshrc}" > "${tmpfile}"

cat >> "${tmpfile}" <<'EOF'

# >>> hybrid-transcribe env >>>
export GROQ_API_KEY="$(security find-generic-password -a "$USER" -s groq_api_key -w 2>/dev/null)"
export YTDLP_COOKIES_FROM_BROWSER="${YTDLP_COOKIES_FROM_BROWSER:-chrome}"
# <<< hybrid-transcribe env <<<
EOF

mv "${tmpfile}" "${zshrc}"
chmod 600 "${zshrc}"

print "Saved. New terminal windows will load GROQ_API_KEY automatically."
print "For this current shell, run: source ~/.zshrc"
