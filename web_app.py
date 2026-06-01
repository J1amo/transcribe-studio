#!/usr/bin/env python3
from __future__ import annotations

import os
import shutil
import subprocess
import tempfile
import threading
import time
import uuid
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from flask import Flask, jsonify, request, send_file, send_from_directory
from werkzeug.utils import secure_filename

import transcribe


APP_ROOT = Path(__file__).resolve().parent
STATIC_DIR = APP_ROOT / "web" / "static"
RUNS_DIR = APP_ROOT / ".web-runs"
DEFAULT_PORT = 8787


app = Flask(__name__, static_folder=str(STATIC_DIR), static_url_path="/static")
app.config["MAX_CONTENT_LENGTH"] = 8 * 1024 * 1024 * 1024


@dataclass
class Job:
    id: str
    source_name: str
    created_at: float = field(default_factory=time.time)
    status: str = "queued"
    stage: str = "Queued"
    progress: int = 5
    logs: list[str] = field(default_factory=list)
    transcript: str = ""
    output_path: str | None = None
    error: str | None = None
    finished_at: float | None = None


jobs: dict[str, Job] = {}
jobs_lock = threading.Lock()


def public_job(job: Job) -> dict[str, Any]:
    return {
        "id": job.id,
        "sourceName": job.source_name,
        "createdAt": job.created_at,
        "status": job.status,
        "stage": job.stage,
        "progress": job.progress,
        "logs": job.logs[-120:],
        "transcript": job.transcript,
        "downloadUrl": f"/api/jobs/{job.id}/download" if job.output_path else None,
        "error": job.error,
        "finishedAt": job.finished_at,
    }


def mutate_job(job_id: str, **updates: Any) -> None:
    with jobs_lock:
        job = jobs[job_id]
        for key, value in updates.items():
            setattr(job, key, value)


def log_job(job_id: str, message: str) -> None:
    timestamp = time.strftime("%H:%M:%S")
    with jobs_lock:
        jobs[job_id].logs.append(f"[{timestamp}] {message}")


def resolve_groq_api_key() -> str | None:
    key = os.getenv("GROQ_API_KEY")
    if key:
        return key

    try:
        result = subprocess.run(
            ["security", "find-generic-password", "-s", "groq_api_key", "-w"],
            check=True,
            text=True,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
        )
    except (FileNotFoundError, subprocess.CalledProcessError):
        return None

    key = result.stdout.strip()
    return key or None


def ensure_environment() -> None:
    missing_tools = [tool for tool in ("ffmpeg", "ffprobe") if not shutil.which(tool)]
    if missing_tools:
        raise RuntimeError(f"Missing tool(s): {', '.join(missing_tools)}")
    if not resolve_groq_api_key():
        raise RuntimeError("GROQ_API_KEY is not available. Run Set Groq Key.command first.")


def transcribe_job(
    job_id: str,
    *,
    input_value: str,
    source_name: str,
    is_uploaded_file: bool,
    model: str,
    language: str | None,
    bitrate: str,
    chunk_minutes: float,
    max_upload_mb: float,
) -> None:
    OpenAI, yt_dlp = transcribe.require_imports()
    api_key = resolve_groq_api_key()
    if not api_key:
        raise RuntimeError("GROQ_API_KEY is not available. Run Set Groq Key.command first.")

    client = OpenAI(api_key=api_key, base_url=transcribe.DEFAULT_GROQ_BASE_URL)
    job_dir = RUNS_DIR / job_id
    job_dir.mkdir(parents=True, exist_ok=True)
    output_path = job_dir / "transcript.txt"
    uploaded_path = Path(input_value) if is_uploaded_file else None

    try:
        with tempfile.TemporaryDirectory(prefix=f"web-transcribe-{job_id}-") as temp_name:
            work_dir = Path(temp_name)

            mutate_job(job_id, status="running", stage="Reading input", progress=10)
            log_job(job_id, f"Source: {source_name}")
            log_job(job_id, f"Model: {model}")

            if is_uploaded_file:
                source = Path(input_value)
                if not source.exists():
                    raise FileNotFoundError(f"Uploaded file is missing: {source}")
                log_job(job_id, "Using uploaded local file.")
            else:
                if transcribe.is_wechat_channels_url(input_value):
                    mutate_job(job_id, stage="Downloading WeChat Channels video", progress=20)
                    log_job(
                        job_id,
                        "Submitting WeChat Channels URL to wx_channels_download local API "
                        f"({transcribe.resolve_wechat_channels_api_base()}).",
                    )
                else:
                    mutate_job(job_id, stage="Downloading audio", progress=20)
                    log_job(job_id, "Downloading best available audio with yt-dlp.")
                source = transcribe.get_source_media(
                    yt_dlp,
                    input_value,
                    work_dir,
                    cookies=None,
                    cookies_from_browser=os.getenv(transcribe.DEFAULT_COOKIES_BROWSER_ENV),
                )
                if transcribe.is_wechat_channels_url(input_value):
                    log_job(job_id, f"WeChat Channels media downloaded: {source.name}.")

            mutate_job(job_id, stage="Compressing audio", progress=40)
            log_job(job_id, "Compressing to 16 kHz mono MP3.")
            compressed = transcribe.compress_audio(source, work_dir / "compressed_payload.mp3", bitrate=bitrate)
            compressed_size = transcribe.file_size_mb(compressed)
            log_job(job_id, f"Compressed size: {compressed_size:.2f} MB.")

            if compressed_size <= max_upload_mb:
                files = [compressed]
            else:
                mutate_job(job_id, stage="Splitting audio", progress=55)
                log_job(job_id, "Compressed audio is large; splitting into upload-safe chunks.")
                files = transcribe.chunk_audio(
                    compressed,
                    work_dir / "chunks",
                    chunk_seconds=max(60, int(chunk_minutes * 60)),
                )
                for chunk in files:
                    chunk_size = transcribe.file_size_mb(chunk)
                    if chunk_size > max_upload_mb:
                        raise RuntimeError(
                            f"{chunk.name} is {chunk_size:.2f} MB. Use a smaller chunk length."
                        )

            transcripts: list[str] = []
            for index, audio_path in enumerate(files, start=1):
                progress = 60 + int((index - 1) / max(len(files), 1) * 30)
                mutate_job(job_id, stage=f"Transcribing part {index} of {len(files)}", progress=progress)
                log_job(job_id, f"Sending part {index}/{len(files)} to Groq.")
                transcripts.append(
                    transcribe.transcribe_file(
                        client,
                        audio_path,
                        model=model,
                        language=language,
                        response_format="text",
                    )
                )

            final_text = "\n\n".join(part.strip() for part in transcripts if part.strip())
            output_path.write_text(final_text, encoding="utf-8")
            mutate_job(
                job_id,
                status="complete",
                stage="Complete",
                progress=100,
                transcript=final_text,
                output_path=str(output_path),
                finished_at=time.time(),
            )
            log_job(job_id, "Transcript is ready.")
    finally:
        if uploaded_path and uploaded_path.exists():
            uploaded_path.unlink()


def worker(job_id: str, payload: dict[str, Any]) -> None:
    try:
        mutate_job(job_id, status="running", stage="Preparing worker", progress=8)
        log_job(job_id, "Preparing transcription worker.")
        transcribe_job(job_id, **payload)
    except SystemExit as exc:
        message = str(exc) or "Worker stopped during startup."
        mutate_job(
            job_id,
            status="error",
            stage="Failed",
            progress=100,
            error=message,
            finished_at=time.time(),
        )
        log_job(job_id, f"Error: {message}")
    except Exception as exc:
        mutate_job(
            job_id,
            status="error",
            stage="Failed",
            progress=100,
            error=str(exc),
            finished_at=time.time(),
        )
        log_job(job_id, f"Error: {exc}")


@app.get("/")
def index() -> Any:
    return send_from_directory(STATIC_DIR, "index.html")


@app.get("/api/health")
def health() -> Any:
    wechat_channels_api_base = ""
    wechat_channels_api_error = ""
    try:
        wechat_channels_api_base = transcribe.resolve_wechat_channels_api_base()
    except RuntimeError as exc:
        wechat_channels_api_error = str(exc)

    return jsonify(
        {
            "ok": True,
            "groqKey": bool(resolve_groq_api_key()),
            "ffmpeg": shutil.which("ffmpeg"),
            "ffprobe": shutil.which("ffprobe"),
            "cookiesBrowser": os.getenv(transcribe.DEFAULT_COOKIES_BROWSER_ENV) or "",
            "wechatChannelsApiBase": wechat_channels_api_base,
            "wechatChannelsApiError": wechat_channels_api_error,
            "defaultModel": transcribe.DEFAULT_MODEL,
            "models": transcribe.SUPPORTED_TRANSCRIPTION_MODELS,
        }
    )


@app.post("/api/jobs")
def create_job() -> Any:
    ensure_environment()

    url = (request.form.get("url") or "").strip()
    upload = request.files.get("file")
    model = (request.form.get("model") or transcribe.DEFAULT_MODEL).strip()
    language = (request.form.get("language") or "").strip() or None
    bitrate = (request.form.get("bitrate") or "24k").strip()
    chunk_minutes = float(request.form.get("chunkMinutes") or 20)
    max_upload_mb = float(request.form.get("maxUploadMb") or 24)

    has_upload = bool(upload and upload.filename)
    if not url and not has_upload:
        return jsonify({"error": "Paste a URL or choose a local media file."}), 400
    if url and has_upload:
        return jsonify({"error": "Use either a URL or a local file, not both."}), 400
    if model not in transcribe.SUPPORTED_TRANSCRIPTION_MODELS:
        return jsonify({"error": f"Unsupported transcription model: {model}"}), 400

    job_id = uuid.uuid4().hex
    job_dir = RUNS_DIR / job_id
    job_dir.mkdir(parents=True, exist_ok=True)

    if has_upload:
        assert upload is not None
        safe_name = secure_filename(upload.filename or "upload")
        if not safe_name:
            safe_name = "upload"
        upload_path = job_dir / safe_name
        upload.save(upload_path)
        source_name = upload.filename or safe_name
        input_value = str(upload_path)
        is_uploaded_file = True
    else:
        source_name = url
        input_value = url
        is_uploaded_file = False

    job = Job(id=job_id, source_name=source_name)
    with jobs_lock:
        jobs[job_id] = job

    payload = {
        "input_value": input_value,
        "source_name": source_name,
        "is_uploaded_file": is_uploaded_file,
        "model": model,
        "language": language,
        "bitrate": bitrate,
        "chunk_minutes": chunk_minutes,
        "max_upload_mb": max_upload_mb,
    }
    thread = threading.Thread(target=worker, args=(job_id, payload), daemon=True)
    thread.start()

    return jsonify(public_job(job)), 202


@app.get("/api/jobs/<job_id>")
def get_job(job_id: str) -> Any:
    with jobs_lock:
        job = jobs.get(job_id)
        if not job:
            return jsonify({"error": "Job not found."}), 404
        return jsonify(public_job(job))


@app.get("/api/jobs/<job_id>/download")
def download_job(job_id: str) -> Any:
    with jobs_lock:
        job = jobs.get(job_id)
        if not job or not job.output_path:
            return jsonify({"error": "Transcript is not ready."}), 404
        output_path = Path(job.output_path)

    return send_file(output_path, as_attachment=True, download_name="transcript.txt")


def main() -> int:
    RUNS_DIR.mkdir(parents=True, exist_ok=True)
    port = int(os.getenv("TRANSCRIBE_WEB_PORT", str(DEFAULT_PORT)))
    app.run(host="127.0.0.1", port=port, debug=False)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
