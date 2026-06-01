# Privacy

Transcribe Studio is a local-first tool, but transcription is not fully local.

## What Stays Local

- The web UI and queue run on your machine.
- URL downloads and local media compression happen on your machine.
- WeChat Channels links are handed to your configured local
  `wx_channels_download` API when that integration is used.
- Uploaded local media is stored temporarily under `.web-runs/` and removed
  after processing.
- Transcripts are stored locally in `.web-runs/<job-id>/transcript.txt`.

## What Leaves Your Machine

- Compressed audio chunks are uploaded to Groq for transcription.
- Online video URLs are fetched by `yt-dlp` from the source website.
- WeChat Channels downloads are fetched by the external `wx_channels_download`
  service according to its own configuration.

## What Is Not Collected

This project does not include telemetry, analytics, or remote logging.

## Your Responsibilities

Only transcribe content you have permission to access and process. Do not use
the tool to bypass DRM, paywalls, private access controls, or platform rules.
