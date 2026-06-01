# Transcribe Studio

Local-first video and audio transcription for online URLs and local media files.

Transcribe Studio runs a small web app on your machine. It uses `yt-dlp` to
fetch supported online media, `ffmpeg` to compress and chunk audio, and Groq's
OpenAI-compatible Whisper API for fast cloud transcription.

![Transcribe Studio screenshot](transcribe-studio-screenshot.png)

## Features

- Paste supported video links such as YouTube, X/Twitter, Bilibili, TikTok,
  Instagram, Vimeo, Dailymotion, Twitch, Reddit, and many others supported by
  `yt-dlp`.
- Paste WeChat Channels share links when the local `wx_channels_download` API is
  running.
- Drag one or more local video or audio files into the web app.
- Batch local imports run in parallel and produce one `.md` transcript per source file.
- Choose Groq transcription model:
  - `whisper-large-v3-turbo`: faster and lower cost.
  - `whisper-large-v3`: higher accuracy.
- Auto language detection, with optional Chinese or English hints.
- Automatic 16 kHz mono MP3 compression and upload-safe chunking.
- Local transcript viewing, copying, and download.
- macOS Keychain helper for Groq API keys.
- Optional weekly auto-update for the downloader stack.

## What This Is Not

This project is not a DRM bypass tool, paywall bypass tool, or private-content
scraper. Only process media that you have permission to access and transcribe.

Some websites may fail when their anti-bot or media delivery changes. Keeping
`yt-dlp[default]` updated usually fixes many URL extraction issues.

## Requirements

- macOS or another Unix-like system
- Python 3.10+
- `ffmpeg` and `ffprobe`
- Groq API key
- Optional: Chrome login session for sites that require cookies
- Optional: `ltaoo/wx_channels_download` for WeChat Channels link automation

On macOS, install ffmpeg with:

```bash
brew install ffmpeg
```

## Setup

Clone the repository, then run:

```bash
./setup.zsh
```

This creates `.venv`, installs Python dependencies, and optionally symlinks the
`transcribe-video` helper into `~/.local/bin`.

Set your Groq API key:

```bash
./set_groq_key.zsh
```

Or double-click:

```text
Set Groq Key.command
```

The key is stored in macOS Keychain. It is not written into the project files.

## Start The Web App

```bash
.venv/bin/python web_app.py
```

Then open:

```text
http://127.0.0.1:8787
```

On macOS you can also double-click:

```text
Start Transcribe Studio.command
```

## Use The CLI

Transcribe an online URL:

```bash
./transcribe-video "https://youtu.be/..."
```

Transcribe a local file:

```bash
./transcribe-video ~/Movies/local-video.mp4
```

## Batch Local Imports

In the web app, select or drag multiple local media files at once. Each file is
queued as its own transcription job and writes a Markdown transcript named after
the source video, for example `meeting-recording.md`.

When the batch finishes, use **Download all** to save a zip containing the
individual Markdown files. Each completed job can also be downloaded separately.

## Groq Transcription Limits

The app uses Groq's OpenAI-compatible audio transcription API. Groq limits are
organization-specific, so the exact values for your key are always the values in
the Groq Console Limits page.

As of the current Groq public docs, the general rate-limit table lists these
conservative transcription limits for both `whisper-large-v3` and
`whisper-large-v3-turbo`:

- 20 requests per minute
- 2,000 requests per day
- 7,200 audio seconds per hour
- 28,800 audio seconds per day

Groq's Supported Models page separately lists Developer Plan limits of
300 RPM / 200K ASH for `whisper-large-v3` and 400 RPM / 400K ASH for
`whisper-large-v3-turbo`.

Transcribe Studio defaults to the conservative public table values and gates
parallel transcription requests accordingly. Override these values when your
Groq account has higher limits:

```bash
export TRANSCRIBE_GROQ_REQUESTS_PER_MINUTE="20"
export TRANSCRIBE_GROQ_AUDIO_SECONDS_PER_HOUR="7200"
export TRANSCRIBE_GROQ_CONCURRENCY="20"
export TRANSCRIBE_MAX_PARALLEL_FILES="20"
export TRANSCRIBE_GROQ_TIMEOUT_SECONDS="180"
export TRANSCRIBE_GROQ_MAX_RETRIES="2"
export TRANSCRIBE_GROQ_RETRY_BACKOFF_SECONDS="3"
```

For a Developer Plan account using the default turbo model, that would usually
mean setting request rate and concurrency to `400` and audio seconds per hour to
`400000`, subject to the exact limits shown in your Groq Console.

Groq requests are explicitly timed out and retried so one hung upload cannot
leave a batch at `60%` forever.

Choose an output file:

```bash
./transcribe-video "https://x.com/user/status/..." transcript.txt
```

Use a specific model:

```bash
.venv/bin/python transcribe.py "https://youtu.be/..." \
  --model whisper-large-v3 \
  --output transcript.txt
```

Run environment checks:

```bash
.venv/bin/python transcribe.py --check
```

## Login Once For Restricted Content

For websites that need your browser login session, log in once in your normal
browser and let `yt-dlp` read the browser cookies.

For Chrome:

```bash
export YTDLP_COOKIES_FROM_BROWSER="chrome"
```

For Safari:

```bash
export YTDLP_COOKIES_FROM_BROWSER="safari"
```

Browser cookies are sensitive. Only enable this on a machine you trust.

## WeChat Channels

WeChat Channels is not directly supported by the current `yt-dlp` extractor set.
For one-link transcription, run `ltaoo/wx_channels_download` as the local
WeChat Channels downloader first. Transcribe Studio then submits the pasted
WeChat Channels URL to that local API, waits for the downloaded video, and sends
the resulting media through the normal transcription pipeline.

Default local API:

```bash
export WECHAT_CHANNELS_API_BASE="http://127.0.0.1:2022"
```

Workflow:

1. Start `wx_video_download` and complete its first-run certificate/proxy setup.
2. Keep it running while Transcribe Studio processes WeChat Channels links.
3. Paste a `https://weixin.qq.com/sph/...` or `channels.weixin.qq.com` link into
   Transcribe Studio.

If the local downloader is not running or cannot resolve the link, Transcribe
Studio will fail the job with a setup error instead of silently falling back.
You can still use the local-file workflow by saving or screen-recording the
video and dropping the `.mp4` or `.mov` file into the app.

## Auto Update

Install the weekly downloader-stack updater:

```bash
./install_auto_update.zsh
```

It updates only `yt-dlp[default]`, including site extractors and YouTube
challenge solver dependencies. It runs every Saturday at 09:00 local time.

Run the same update manually:

```bash
./update_transcribe_stack.zsh
```

Remove the updater:

```bash
./uninstall_auto_update.zsh
```

Logs are written to:

```text
logs/auto-update.log
```

## Start On Login

Install the macOS login item for the web app:

```bash
./install_autostart.zsh
```

It starts Transcribe Studio at:

```text
http://127.0.0.1:8787
```

Remove the login item:

```bash
./uninstall_autostart.zsh
```

## Supported Sites

Supported URL sources are determined by your installed `yt-dlp` version:

```bash
.venv/bin/python -m yt_dlp --list-extractors
```

This project also supports local media files, which is the most reliable path
for recordings, meetings, courses, and platforms that do not expose stable media
URLs.

## Privacy

The app is local-first but not fully offline. Audio chunks are uploaded to Groq
for transcription. See [PRIVACY.md](PRIVACY.md).

## Security

Do not commit API keys, browser cookies, media files, transcripts, or logs. See
[SECURITY.md](SECURITY.md).

## License

MIT. See [LICENSE](LICENSE).
