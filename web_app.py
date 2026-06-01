#!/usr/bin/env python3
from __future__ import annotations

import os
import io
import shutil
import subprocess
import tempfile
import threading
import time
import uuid
import zipfile
from collections import deque
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from pathlib import Path, PurePath
from typing import Any

from flask import Flask, jsonify, request, send_file, send_from_directory
from werkzeug.utils import secure_filename

import transcribe


APP_ROOT = Path(__file__).resolve().parent
STATIC_DIR = APP_ROOT / "web" / "static"
RUNS_DIR = APP_ROOT / ".web-runs"
DEFAULT_PORT = 8787
GROQ_FREE_PLAN_REQUESTS_PER_MINUTE = 20
GROQ_FREE_PLAN_AUDIO_SECONDS_PER_HOUR = 7200


app = Flask(__name__, static_folder=str(STATIC_DIR), static_url_path="/static")
app.config["MAX_CONTENT_LENGTH"] = 8 * 1024 * 1024 * 1024


def read_positive_int_env(name: str, default: int) -> int:
    value = os.getenv(name)
    if not value:
        return default
    try:
        parsed = int(value)
    except ValueError:
        return default
    return parsed if parsed > 0 else default


def read_positive_float_env(name: str, default: float) -> float:
    value = os.getenv(name)
    if not value:
        return default
    try:
        parsed = float(value)
    except ValueError:
        return default
    return parsed if parsed > 0 else default


GROQ_REQUESTS_PER_MINUTE = read_positive_int_env(
    "TRANSCRIBE_GROQ_REQUESTS_PER_MINUTE",
    GROQ_FREE_PLAN_REQUESTS_PER_MINUTE,
)
GROQ_AUDIO_SECONDS_PER_HOUR = read_positive_int_env(
    "TRANSCRIBE_GROQ_AUDIO_SECONDS_PER_HOUR",
    GROQ_FREE_PLAN_AUDIO_SECONDS_PER_HOUR,
)
GROQ_MAX_CONCURRENT_REQUESTS = min(
    read_positive_int_env("TRANSCRIBE_GROQ_CONCURRENCY", GROQ_REQUESTS_PER_MINUTE),
    GROQ_REQUESTS_PER_MINUTE,
)
MAX_PARALLEL_FILES = read_positive_int_env(
    "TRANSCRIBE_MAX_PARALLEL_FILES",
    GROQ_MAX_CONCURRENT_REQUESTS,
)
GROQ_REQUEST_TIMEOUT_SECONDS = read_positive_float_env("TRANSCRIBE_GROQ_TIMEOUT_SECONDS", 180.0)
GROQ_MAX_RETRIES = read_positive_int_env("TRANSCRIBE_GROQ_MAX_RETRIES", 2)
GROQ_RETRY_BACKOFF_SECONDS = read_positive_float_env("TRANSCRIBE_GROQ_RETRY_BACKOFF_SECONDS", 3.0)


class RollingRateLimiter:
    def __init__(self, limit: int, window_seconds: int) -> None:
        self.limit = max(1, limit)
        self.window_seconds = window_seconds
        self.events: deque[tuple[float, float]] = deque()
        self.lock = threading.Lock()

    def reserve(self, amount: float = 1.0) -> float:
        reservation = min(max(amount, 0.0), float(self.limit))
        if reservation <= 0:
            return 0.0

        started_at = time.monotonic()
        while True:
            with self.lock:
                now = time.monotonic()
                cutoff = now - self.window_seconds
                while self.events and self.events[0][0] <= cutoff:
                    self.events.popleft()

                used = sum(event_amount for _, event_amount in self.events)
                if used + reservation <= self.limit:
                    self.events.append((now, reservation))
                    return time.monotonic() - started_at

                oldest_at = self.events[0][0] if self.events else now
                wait_seconds = max(0.25, oldest_at + self.window_seconds - now)

            time.sleep(min(wait_seconds, 5.0))


groq_request_gate = threading.BoundedSemaphore(GROQ_MAX_CONCURRENT_REQUESTS)
groq_request_limiter = RollingRateLimiter(GROQ_REQUESTS_PER_MINUTE, 60)
groq_audio_limiter = RollingRateLimiter(GROQ_AUDIO_SECONDS_PER_HOUR, 60 * 60)
job_executor = ThreadPoolExecutor(max_workers=MAX_PARALLEL_FILES, thread_name_prefix="transcribe-job")


@dataclass
class Job:
    id: str
    source_name: str
    download_name: str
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
batches: dict[str, list[str]] = {}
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
        "downloadName": job.download_name,
        "error": job.error,
        "finishedAt": job.finished_at,
    }


def markdown_filename(source_name: str, fallback: str = "transcript") -> str:
    raw_name = PurePath((source_name or fallback).replace("\\", "/")).name
    stem = Path(raw_name).stem.strip() or fallback
    cleaned = "".join("-" if char in '/\\:\0' else char for char in stem).strip(" .")
    if not cleaned:
        cleaned = fallback
    return f"{cleaned[:160].rstrip(' .') or fallback}.md"


def unique_archive_name(name: str, used_names: set[str]) -> str:
    path = Path(name)
    stem = path.stem or "transcript"
    suffix = path.suffix or ".md"
    candidate = f"{stem}{suffix}"
    index = 2
    while candidate in used_names:
        candidate = f"{stem}-{index}{suffix}"
        index += 1
    used_names.add(candidate)
    return candidate


def recover_completed_job(job_id: str) -> Job | None:
    job_dir = RUNS_DIR / job_id
    if not job_dir.is_dir():
        return None

    outputs = sorted(job_dir.glob("*.md"), key=lambda item: item.stat().st_mtime, reverse=True)
    if not outputs:
        return None

    output_path = outputs[0]
    transcript = output_path.read_text(encoding="utf-8", errors="replace")
    source_name = output_path.stem
    job = Job(
        id=job_id,
        source_name=source_name,
        download_name=output_path.name,
        status="complete",
        stage="Complete",
        progress=100,
        transcript=transcript,
        output_path=str(output_path),
        finished_at=output_path.stat().st_mtime,
    )
    job.logs.append("[recovered] Transcript was restored from local disk.")
    with jobs_lock:
        jobs[job_id] = job
    return job


def recover_completed_jobs() -> list[Job]:
    recovered: list[Job] = []
    if not RUNS_DIR.is_dir():
        return recovered

    for job_dir in sorted(RUNS_DIR.iterdir(), key=lambda item: item.stat().st_mtime):
        if not job_dir.is_dir():
            continue
        with jobs_lock:
            existing = jobs.get(job_dir.name)
        if existing and existing.status == "complete" and existing.output_path:
            recovered.append(existing)
            continue
        job = recover_completed_job(job_dir.name)
        if job:
            recovered.append(job)
    return recovered


def mutate_job(job_id: str, **updates: Any) -> None:
    with jobs_lock:
        job = jobs[job_id]
        for key, value in updates.items():
            setattr(job, key, value)


def log_job(job_id: str, message: str) -> None:
    timestamp = time.strftime("%H:%M:%S")
    with jobs_lock:
        jobs[job_id].logs.append(f"[{timestamp}] {message}")


def transcribe_file_with_limits(
    job_id: str,
    client: object,
    audio_path: Path,
    *,
    model: str,
    language: str | None,
) -> str:
    duration_seconds = transcribe.audio_duration_seconds(audio_path)
    last_error: Exception | None = None

    for attempt in range(1, GROQ_MAX_RETRIES + 2):
        waited_for_audio = groq_audio_limiter.reserve(duration_seconds)
        if waited_for_audio >= 1:
            log_job(job_id, f"Waited {waited_for_audio:.0f}s for Groq audio-hour limit.")

        groq_request_gate.acquire()
        try:
            waited_for_request = groq_request_limiter.reserve()
            if waited_for_request >= 1:
                log_job(job_id, f"Waited {waited_for_request:.0f}s for Groq request-rate limit.")
            return transcribe.transcribe_file(
                client,
                audio_path,
                model=model,
                language=language,
                response_format="text",
            )
        except Exception as exc:
            last_error = exc
            if attempt > GROQ_MAX_RETRIES:
                break
            log_job(
                job_id,
                f"Groq request attempt {attempt} failed: {exc}. Retrying in {GROQ_RETRY_BACKOFF_SECONDS:.0f}s.",
            )
            time.sleep(GROQ_RETRY_BACKOFF_SECONDS * attempt)
        finally:
            groq_request_gate.release()

    raise RuntimeError(f"Groq transcription failed after {GROQ_MAX_RETRIES + 1} attempts: {last_error}")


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
    output_name: str,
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

    client = OpenAI(
        api_key=api_key,
        base_url=transcribe.DEFAULT_GROQ_BASE_URL,
        timeout=GROQ_REQUEST_TIMEOUT_SECONDS,
        max_retries=0,
    )
    job_dir = RUNS_DIR / job_id
    job_dir.mkdir(parents=True, exist_ok=True)
    output_path = job_dir / output_name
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
                    transcribe_file_with_limits(
                        job_id,
                        client,
                        audio_path,
                        model=model,
                        language=language,
                    )
                )

            final_text = "\n\n".join(part.strip() for part in transcripts if part.strip())
            output_path.write_text(final_text.rstrip() + "\n", encoding="utf-8")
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
            "groqLimits": {
                "requestsPerMinute": GROQ_REQUESTS_PER_MINUTE,
                "audioSecondsPerHour": GROQ_AUDIO_SECONDS_PER_HOUR,
                "maxConcurrentRequests": GROQ_MAX_CONCURRENT_REQUESTS,
                "maxParallelFiles": MAX_PARALLEL_FILES,
                "requestTimeoutSeconds": GROQ_REQUEST_TIMEOUT_SECONDS,
                "maxRetries": GROQ_MAX_RETRIES,
            },
        }
    )


@app.post("/api/jobs")
def create_job() -> Any:
    ensure_environment()

    url = (request.form.get("url") or "").strip()
    uploads = [upload for upload in request.files.getlist("file") if upload and upload.filename]
    model = (request.form.get("model") or transcribe.DEFAULT_MODEL).strip()
    language = (request.form.get("language") or "").strip() or None
    bitrate = (request.form.get("bitrate") or "24k").strip()
    chunk_minutes = float(request.form.get("chunkMinutes") or 20)
    max_upload_mb = float(request.form.get("maxUploadMb") or 24)

    has_upload = bool(uploads)
    if not url and not has_upload:
        return jsonify({"error": "Paste a URL or choose one or more local media files."}), 400
    if url and has_upload:
        return jsonify({"error": "Use either a URL or local files, not both."}), 400
    if model not in transcribe.SUPPORTED_TRANSCRIPTION_MODELS:
        return jsonify({"error": f"Unsupported transcription model: {model}"}), 400

    created_jobs: list[Job] = []

    def enqueue_job(
        *,
        job_id: str | None = None,
        source_name: str,
        input_value: str,
        is_uploaded_file: bool,
    ) -> Job:
        resolved_job_id = job_id or uuid.uuid4().hex
        output_name = markdown_filename(source_name)
        job = Job(id=resolved_job_id, source_name=source_name, download_name=output_name)
        with jobs_lock:
            jobs[resolved_job_id] = job

        payload = {
            "input_value": input_value,
            "source_name": source_name,
            "output_name": output_name,
            "is_uploaded_file": is_uploaded_file,
            "model": model,
            "language": language,
            "bitrate": bitrate,
            "chunk_minutes": chunk_minutes,
            "max_upload_mb": max_upload_mb,
        }
        job_executor.submit(worker, resolved_job_id, payload)
        return job

    if has_upload:
        for upload in uploads:
            job_id = uuid.uuid4().hex
            job_dir = RUNS_DIR / job_id
            job_dir.mkdir(parents=True, exist_ok=True)
            safe_name = secure_filename(upload.filename or "upload")
            if not safe_name:
                safe_name = f"upload-{job_id[:8]}"
            upload_path = job_dir / safe_name
            upload.save(upload_path)
            created_jobs.append(
                enqueue_job(
                    job_id=job_id,
                    source_name=upload.filename or safe_name,
                    input_value=str(upload_path),
                    is_uploaded_file=True,
                )
            )
    else:
        created_jobs.append(enqueue_job(source_name=url, input_value=url, is_uploaded_file=False))

    batch_id = uuid.uuid4().hex if len(created_jobs) > 1 else None
    with jobs_lock:
        public_jobs = [public_job(job) for job in created_jobs]
        if batch_id:
            batches[batch_id] = [job.id for job in created_jobs]

    if len(public_jobs) == 1:
        response = dict(public_jobs[0])
        response["jobs"] = public_jobs
    else:
        response = {
            "batchId": batch_id,
            "batchDownloadUrl": f"/api/batches/{batch_id}/download",
            "jobs": public_jobs,
        }

    return jsonify(response), 202


@app.get("/api/batches/<batch_id>")
def get_batch(batch_id: str) -> Any:
    with jobs_lock:
        job_ids = batches.get(batch_id)
        batch_jobs = [jobs[job_id] for job_id in job_ids] if job_ids else []
    if not batch_jobs:
        batch_jobs = recover_completed_jobs()
        if not batch_jobs:
            return jsonify({"error": "Batch not found."}), 404
    return jsonify({"id": batch_id, "jobs": [public_job(job) for job in batch_jobs]})


@app.get("/api/batches/<batch_id>/download")
def download_batch(batch_id: str) -> Any:
    allow_partial = request.args.get("partial") == "1"
    with jobs_lock:
        job_ids = batches.get(batch_id)
        batch_jobs = [jobs[job_id] for job_id in job_ids] if job_ids else []
    if not batch_jobs:
        batch_jobs = recover_completed_jobs()

    unfinished = [job for job in batch_jobs if job.status not in {"complete", "error"}]
    completed = [job for job in batch_jobs if job.status == "complete" and job.output_path]

    if unfinished and not allow_partial:
        return jsonify({"error": "Batch is still running."}), 409
    if not completed:
        return jsonify({"error": "No completed transcripts are available."}), 404

    archive = io.BytesIO()
    used_names: set[str] = set()
    with zipfile.ZipFile(archive, "w", compression=zipfile.ZIP_DEFLATED) as bundle:
        for job in completed:
            assert job.output_path is not None
            bundle.write(
                Path(job.output_path),
                arcname=unique_archive_name(job.download_name, used_names),
            )

    archive.seek(0)
    return send_file(
        archive,
        as_attachment=True,
        download_name="transcripts.zip",
        mimetype="application/zip",
    )


@app.get("/api/jobs/<job_id>")
def get_job(job_id: str) -> Any:
    with jobs_lock:
        job = jobs.get(job_id)
    if not job:
        job = recover_completed_job(job_id)
        if not job:
            return jsonify({"error": "Job not found."}), 404
    with jobs_lock:
        return jsonify(public_job(job))


@app.get("/api/jobs/<job_id>/download")
def download_job(job_id: str) -> Any:
    with jobs_lock:
        job = jobs.get(job_id)
    if not job:
        job = recover_completed_job(job_id)
    if not job or not job.output_path:
        return jsonify({"error": "Transcript is not ready."}), 404
    with jobs_lock:
        output_path = Path(job.output_path)
        download_name = job.download_name

    return send_file(output_path, as_attachment=True, download_name=download_name)


def main() -> int:
    RUNS_DIR.mkdir(parents=True, exist_ok=True)
    port = int(os.getenv("TRANSCRIBE_WEB_PORT", str(DEFAULT_PORT)))
    app.run(host="127.0.0.1", port=port, debug=False)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
