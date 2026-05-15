# Security

## Secrets

Do not commit API keys, cookies, media files, transcripts, or logs. On macOS,
the recommended flow stores the Groq API key in Keychain:

```bash
./set_groq_key.zsh
```

The app reads `GROQ_API_KEY` from the environment first, then falls back to the
Keychain item named `groq_api_key`.

## Local Server

The web app binds to `127.0.0.1` by default. Do not expose it to a public
network without adding authentication and request limits.

## Browser Cookies

`yt-dlp` can read browser cookies when `YTDLP_COOKIES_FROM_BROWSER` is set.
Only enable this on a machine you trust.

## Reporting

If you find a vulnerability, open a private security advisory if the repository
supports it, or contact the maintainers without posting secrets publicly.
