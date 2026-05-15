#!/bin/zsh
cd "${0:A:h}" || exit 1
./set_groq_key.zsh
print
print "Press Enter to close this window."
read -r _
