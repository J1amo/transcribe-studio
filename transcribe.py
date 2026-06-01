#!/usr/bin/env python3
from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.parse import quote, unquote, urlparse
from urllib.request import Request, urlopen


DEFAULT_MODEL = "whisper-large-v3-turbo"
DEFAULT_GROQ_BASE_URL = "https://api.groq.com/openai/v1"
DEFAULT_COOKIES_BROWSER_ENV = "YTDLP_COOKIES_FROM_BROWSER"
DEFAULT_WECHAT_CHANNELS_API_BASE = "http://127.0.0.1:2022"
WECHAT_CHANNELS_API_BASE_ENV = "WECHAT_CHANNELS_API_BASE"
WECHAT_CHANNELS_TIMEOUT_ENV = "WECHAT_CHANNELS_TIMEOUT_SECONDS"
WECHAT_CHANNELS_POLL_INTERVAL_ENV = "WECHAT_CHANNELS_POLL_INTERVAL_SECONDS"
WECHAT_CHANNELS_POSTPROCESS_DELAY_ENV = "WECHAT_CHANNELS_POSTPROCESS_DELAY_SECONDS"
SUPPORTED_TRANSCRIPTION_MODELS = {
    "whisper-large-v3-turbo": "Fast, lower cost, multilingual transcription",
    "whisper-large-v3": "Higher accuracy, multilingual transcription and translation",
}
YTDLP_FORMAT_SELECTOR = (
    "bestaudio[acodec!=none]/"
    "ba[acodec!=none]/"
    "best[acodec!=none]/"
    "b[acodec!=none]/"
    "best"
)


def is_remote_url(value: str) -> bool:
    parsed = urlparse(value)
    return parsed.scheme in {"http", "https"}


def is_wechat_channels_url(value: str) -> bool:
    parsed = urlparse(value)
    hostname = (parsed.hostname or "").lower()
    if parsed.scheme not in {"http", "https"}:
        return False
    if hostname == "weixin.qq.com" and parsed.path.startswith("/sph/"):
        return True
    return hostname == "channels.weixin.qq.com"


def resolve_wechat_channels_api_base(api_base: str | None = None) -> str:
    value = api_base or os.getenv(WECHAT_CHANNELS_API_BASE_ENV) or DEFAULT_WECHAT_CHANNELS_API_BASE
    parsed = urlparse(value)
    if parsed.scheme not in {"http", "https"} or not parsed.netloc:
        raise RuntimeError(
            f"{WECHAT_CHANNELS_API_BASE_ENV} must be an http(s) URL, got: {value}"
        )
    return value.rstrip("/")


def resolve_local_input(value: str) -> Path:
    parsed = urlparse(value)
    if parsed.scheme == "file":
        path = Path(unquote(parsed.path))
    else:
        path = Path(value).expanduser()
    return path.resolve()


def run(cmd: list[str], *, capture: bool = False) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        cmd,
        check=True,
        text=True,
        stdout=subprocess.PIPE if capture else None,
        stderr=subprocess.PIPE if capture else None,
    )


def require_imports() -> tuple[object, object]:
    try:
        from openai import OpenAI
    except ImportError as exc:
        raise SystemExit(
            "Missing dependency: openai. Run: python3 -m pip install -r requirements.txt"
        ) from exc

    try:
        import yt_dlp
    except ImportError as exc:
        raise SystemExit(
            "Missing dependency: yt-dlp. Run: python3 -m pip install -r requirements.txt"
        ) from exc

    return OpenAI, yt_dlp


def _env_float(name: str, default: float) -> float:
    value = os.getenv(name)
    if not value:
        return default
    try:
        return float(value)
    except ValueError:
        raise RuntimeError(f"{name} must be a number, got: {value}") from None


def check_environment() -> int:
    print("Python:", sys.version.split()[0])
    print("ffmpeg:", shutil.which("ffmpeg") or "NOT FOUND")
    print("ffprobe:", shutil.which("ffprobe") or "NOT FOUND")
    print("GROQ_API_KEY:", "set" if os.getenv("GROQ_API_KEY") else "not set")
    print(
        f"{DEFAULT_COOKIES_BROWSER_ENV}:",
        os.getenv(DEFAULT_COOKIES_BROWSER_ENV) or "not set",
    )
    print(
        f"{WECHAT_CHANNELS_API_BASE_ENV}:",
        os.getenv(WECHAT_CHANNELS_API_BASE_ENV) or f"{DEFAULT_WECHAT_CHANNELS_API_BASE} (default)",
    )

    try:
        require_imports()
        print("Python packages: ok")
    except SystemExit as exc:
        print(exc, file=sys.stderr)
        return 1

    missing_tools = [tool for tool in ("ffmpeg", "ffprobe") if not shutil.which(tool)]
    if missing_tools:
        print(f"Missing tool(s): {', '.join(missing_tools)}", file=sys.stderr)
        print("Install on macOS with: brew install ffmpeg", file=sys.stderr)
        return 1

    return 0


def _wechat_channels_url(api_base: str, path: str) -> str:
    if not path.startswith("/"):
        path = "/" + path
    return resolve_wechat_channels_api_base(api_base) + path


def _wechat_channels_json(
    method: str,
    url: str,
    *,
    payload: dict[str, object] | None = None,
    timeout: float = 15.0,
) -> dict[str, object]:
    body = None
    headers = {"Accept": "application/json"}
    if payload is not None:
        body = json.dumps(payload).encode("utf-8")
        headers["Content-Type"] = "application/json"

    request = Request(url, data=body, headers=headers, method=method)
    try:
        with urlopen(request, timeout=timeout) as response:
            text = response.read().decode("utf-8")
    except HTTPError as exc:
        text = exc.read().decode("utf-8", errors="replace")
        raise RuntimeError(f"wx_channels_download API returned HTTP {exc.code}: {text[:300]}") from exc
    except URLError as exc:
        raise RuntimeError(
            "Cannot reach wx_channels_download API. Start wx_video_download first, "
            f"or set {WECHAT_CHANNELS_API_BASE_ENV}. Detail: {exc.reason}"
        ) from exc

    try:
        data = json.loads(text)
    except json.JSONDecodeError as exc:
        raise RuntimeError(f"wx_channels_download API returned non-JSON response: {text[:300]}") from exc
    if not isinstance(data, dict):
        raise RuntimeError("wx_channels_download API returned an unexpected response shape.")
    return data


def _unwrap_wechat_channels_result(response: dict[str, object]) -> object:
    code = response.get("code")
    if code in (0, "0", None):
        return response.get("data", response)
    message = response.get("msg") or response.get("message") or response
    raise RuntimeError(f"wx_channels_download API error: {message}")


def _safe_media_filename(value: object, default: str = "wechat_channels_source.mp4") -> str:
    raw = str(value or "").strip()
    name = Path(raw).name if raw else default
    clean = "".join(ch if ch.isalnum() or ch in " ._-" else "_" for ch in name).strip(" .")
    if not clean:
        clean = default
    if "." not in Path(clean).name:
        clean += ".mp4"
    return clean


def _create_wechat_channels_task(api_base: str, source_url: str) -> str:
    response = _wechat_channels_json(
        "POST",
        _wechat_channels_url(api_base, "/api/task/create_channels"),
        payload={"url": source_url, "mp3": False, "cover": False},
    )
    data = _unwrap_wechat_channels_result(response)
    if isinstance(data, dict):
        task_id = data.get("id")
        if task_id:
            return str(task_id)
    raise RuntimeError("wx_channels_download did not return a task id.")


def _create_wechat_sph_direct_task(api_base: str, source_url: str) -> str:
    response = _wechat_channels_json(
        "GET",
        _wechat_channels_url(api_base, f"/api/channels/parse_sph?url={quote(source_url, safe='')}"),
        timeout=30.0,
    )
    data = _unwrap_wechat_channels_result(response)
    if not isinstance(data, dict):
        raise RuntimeError("wx_channels_download SPH parser returned an unexpected response.")

    feed_payload = data.get("data")
    if not isinstance(feed_payload, dict):
        raise RuntimeError("wx_channels_download SPH parser did not return feed data.")
    feed_info = feed_payload.get("feedInfo")
    if not isinstance(feed_info, dict):
        raise RuntimeError("wx_channels_download SPH parser did not return feedInfo.")

    media_url = feed_info.get("originVideoUrl") or feed_info.get("videoUrl")
    if not isinstance(media_url, str) or not media_url:
        raise RuntimeError("wx_channels_download SPH parser did not return a downloadable video URL.")

    filename = _safe_media_filename(
        f"{feed_info.get('description') or 'wechat_channels'}_{int(time.time())}.mp4"
    )
    create_response = _wechat_channels_json(
        "POST",
        _wechat_channels_url(api_base, "/api/task/create2"),
        payload={"url": media_url, "filename": filename, "dir": "", "extra": {"source": "transcribe-studio"}},
    )
    create_data = _unwrap_wechat_channels_result(create_response)
    if isinstance(create_data, dict):
        task_id = create_data.get("id")
        if task_id:
            return str(task_id)
    raise RuntimeError("wx_channels_download did not return a direct download task id.")


def _fetch_wechat_channels_task(api_base: str, task_id: str) -> dict[str, object] | None:
    response = _wechat_channels_json(
        "GET",
        _wechat_channels_url(api_base, "/api/task/list?status=all&page=1&page_size=200"),
        timeout=10.0,
    )
    data = _unwrap_wechat_channels_result(response)
    if not isinstance(data, dict):
        return None
    tasks = data.get("list")
    if not isinstance(tasks, list):
        return None
    for task in tasks:
        if isinstance(task, dict) and str(task.get("id")) == task_id:
            return task
    return None


def _wait_for_wechat_channels_task(
    api_base: str,
    task_id: str,
    *,
    timeout_seconds: float,
    poll_interval_seconds: float,
) -> dict[str, object]:
    deadline = time.monotonic() + timeout_seconds
    last_status = "unknown"
    while time.monotonic() < deadline:
        task = _fetch_wechat_channels_task(api_base, task_id)
        if task is not None:
            last_status = str(task.get("status") or "unknown")
            if last_status == "done":
                return task
            if last_status == "error":
                raise RuntimeError(f"wx_channels_download task failed: {task}")
        time.sleep(poll_interval_seconds)
    raise TimeoutError(
        f"Timed out waiting for wx_channels_download task {task_id}; last status: {last_status}"
    )


def _download_wechat_channels_task_file(api_base: str, task: dict[str, object], work_dir: Path) -> Path:
    task_id = str(task.get("id") or "")
    if not task_id:
        raise RuntimeError("wx_channels_download task is missing an id.")
    filename = _safe_media_filename(task.get("name"), default="wechat_channels_source.mp4")
    target = work_dir / filename
    tmp_target = target.with_suffix(target.suffix + ".part")
    request = Request(_wechat_channels_url(api_base, f"/file?id={quote(task_id, safe='')}"))
    try:
        with urlopen(request, timeout=120.0) as response, tmp_target.open("wb") as output:
            shutil.copyfileobj(response, output)
    except HTTPError as exc:
        text = exc.read().decode("utf-8", errors="replace")
        raise RuntimeError(f"wx_channels_download could not stream task file: {text[:300]}") from exc
    except URLError as exc:
        raise RuntimeError(f"wx_channels_download file stream failed: {exc.reason}") from exc

    if not tmp_target.exists() or tmp_target.stat().st_size == 0:
        raise RuntimeError("wx_channels_download returned an empty media file.")
    tmp_target.replace(target)
    return target


def download_wechat_channels_media(
    source_url: str,
    work_dir: Path,
    *,
    api_base: str | None = None,
    timeout_seconds: float | None = None,
    poll_interval_seconds: float | None = None,
    postprocess_delay_seconds: float | None = None,
) -> Path:
    if not is_wechat_channels_url(source_url):
        raise RuntimeError(f"Not a WeChat Channels URL: {source_url}")

    resolved_api_base = resolve_wechat_channels_api_base(api_base)
    timeout_seconds = timeout_seconds or _env_float(WECHAT_CHANNELS_TIMEOUT_ENV, 900.0)
    poll_interval_seconds = poll_interval_seconds or _env_float(WECHAT_CHANNELS_POLL_INTERVAL_ENV, 2.0)
    postprocess_delay_seconds = (
        postprocess_delay_seconds
        if postprocess_delay_seconds is not None
        else _env_float(WECHAT_CHANNELS_POSTPROCESS_DELAY_ENV, 2.0)
    )

    print(f">> Stage 1/4: submitting WeChat Channels URL to {resolved_api_base}...")
    try:
        task_id = _create_wechat_channels_task(resolved_api_base, source_url)
    except RuntimeError as exc:
        parsed = urlparse(source_url)
        if parsed.hostname == "weixin.qq.com" and parsed.path.startswith("/sph/"):
            print(">> Direct channel task failed; trying SPH parser fallback...")
            try:
                task_id = _create_wechat_sph_direct_task(resolved_api_base, source_url)
            except RuntimeError as fallback_exc:
                raise RuntimeError(
                    "Could not create a WeChat Channels download task. "
                    "Make sure wx_video_download is running and configured, then retry. "
                    f"Primary error: {exc}; fallback error: {fallback_exc}"
                ) from fallback_exc
        else:
            raise

    print(f">> Waiting for wx_channels_download task {task_id}...")
    task = _wait_for_wechat_channels_task(
        resolved_api_base,
        task_id,
        timeout_seconds=timeout_seconds,
        poll_interval_seconds=max(0.2, poll_interval_seconds),
    )
    if postprocess_delay_seconds > 0:
        time.sleep(postprocess_delay_seconds)
    source = _download_wechat_channels_task_file(resolved_api_base, task, work_dir)
    print(f">> WeChat Channels media ready: {source}")
    return source


def download_audio(
    yt_dlp: object,
    url: str,
    work_dir: Path,
    *,
    cookies: str | None,
    cookies_from_browser: str | None,
) -> Path:
    print(">> Stage 1/4: downloading best available audio with yt-dlp...")
    outtmpl = str(work_dir / "source.%(ext)s")
    opts: dict[str, object] = {
        "format": YTDLP_FORMAT_SELECTOR,
        "outtmpl": outtmpl,
        "noplaylist": True,
        "quiet": False,
        "no_warnings": False,
        "restrictfilenames": True,
    }
    if shutil.which("node"):
        opts["js_runtimes"] = {"node": {}}
    if cookies:
        opts["cookiefile"] = cookies
    if cookies_from_browser:
        opts["cookiesfrombrowser"] = (cookies_from_browser,)

    with yt_dlp.YoutubeDL(opts) as ydl:
        try:
            info = ydl.extract_info(url, download=True)
        except Exception as exc:
            if "Requested format is not available" not in str(exc):
                raise
            print(">> Preferred audio format was not available; retrying with yt-dlp default format...")
            fallback_opts = dict(opts)
            fallback_opts.pop("format", None)
            with yt_dlp.YoutubeDL(fallback_opts) as fallback_ydl:
                info = fallback_ydl.extract_info(url, download=True)
                if "entries" in info:
                    info = next(entry for entry in info["entries"] if entry)
                filename = Path(fallback_ydl.prepare_filename(info))
                if filename.exists():
                    return filename
            candidates = sorted(work_dir.glob("source.*"))
            if candidates:
                return candidates[0]
            raise RuntimeError("yt-dlp fallback finished but no downloaded media file was found.") from exc

        if "entries" in info:
            info = next(entry for entry in info["entries"] if entry)

        filename = Path(ydl.prepare_filename(info))
        if filename.exists():
            return filename

    candidates = sorted(work_dir.glob("source.*"))
    if not candidates:
        raise RuntimeError("yt-dlp finished but no downloaded audio file was found.")
    return candidates[0]


def get_source_media(
    yt_dlp: object,
    input_value: str,
    work_dir: Path,
    *,
    cookies: str | None,
    cookies_from_browser: str | None,
) -> Path:
    if is_remote_url(input_value):
        if is_wechat_channels_url(input_value):
            return download_wechat_channels_media(input_value, work_dir)
        return download_audio(
            yt_dlp,
            input_value,
            work_dir,
            cookies=cookies,
            cookies_from_browser=cookies_from_browser,
        )

    source = resolve_local_input(input_value)
    if not source.exists():
        raise FileNotFoundError(f"Local input file was not found: {source}")
    if not source.is_file():
        raise IsADirectoryError(f"Local input must be a file, not a directory: {source}")

    print(f">> Stage 1/4: using local media file: {source}")
    return source


def compress_audio(source: Path, target: Path, *, bitrate: str) -> Path:
    print(">> Stage 2/4: compressing to 16 kHz mono MP3...")
    run(
        [
            "ffmpeg",
            "-y",
            "-i",
            str(source),
            "-vn",
            "-map",
            "0:a:0",
            "-ar",
            "16000",
            "-ac",
            "1",
            "-b:a",
            bitrate,
            "-codec:a",
            "libmp3lame",
            str(target),
        ]
    )
    return target


def file_size_mb(path: Path) -> float:
    return path.stat().st_size / (1024 * 1024)


def audio_duration_seconds(path: Path) -> float:
    result = run(
        [
            "ffprobe",
            "-v",
            "error",
            "-show_entries",
            "format=duration",
            "-of",
            "default=noprint_wrappers=1:nokey=1",
            str(path),
        ],
        capture=True,
    )
    return float(result.stdout.strip())


def chunk_audio(source: Path, chunks_dir: Path, *, chunk_seconds: int) -> list[Path]:
    print(">> Stage 2b/4: compressed file is large, splitting into upload-safe chunks...")
    chunks_dir.mkdir(parents=True, exist_ok=True)
    duration = audio_duration_seconds(source)
    chunks: list[Path] = []
    start = 0
    index = 1

    while start < duration:
        chunk_path = chunks_dir / f"chunk_{index:03d}.mp3"
        run(
            [
                "ffmpeg",
                "-y",
                "-ss",
                str(start),
                "-i",
                str(source),
                "-t",
                str(chunk_seconds),
                "-c",
                "copy",
                str(chunk_path),
            ]
        )
        if chunk_path.exists() and chunk_path.stat().st_size > 0:
            chunks.append(chunk_path)
        start += chunk_seconds
        index += 1

    return chunks


def transcribe_file(
    client: object,
    audio_path: Path,
    *,
    model: str,
    language: str | None,
    response_format: str,
) -> str:
    kwargs: dict[str, object] = {
        "model": model,
        "response_format": response_format,
        "temperature": 0.0,
    }
    if language:
        kwargs["language"] = language

    with audio_path.open("rb") as audio_file:
        result = client.audio.transcriptions.create(file=audio_file, **kwargs)

    return result if isinstance(result, str) else str(result)


def write_or_print(text: str, output: Path | None) -> None:
    if output:
        output.write_text(text, encoding="utf-8")
        print(f">> Transcript written to: {output}")
    else:
        print("\n================ Transcript ================\n")
        print(text)
        print("\n============================================\n")


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Transcribe an online video URL or a local video/audio file with Groq."
    )
    parser.add_argument("input", nargs="?", help="Video URL or local video/audio file to transcribe.")
    parser.add_argument("--check", action="store_true", help="Check local dependencies and exit.")
    parser.add_argument("--output", type=Path, help="Write transcript to this UTF-8 text file.")
    parser.add_argument(
        "--model",
        default=DEFAULT_MODEL,
        choices=tuple(SUPPORTED_TRANSCRIPTION_MODELS),
        help=f"Groq transcription model, default: {DEFAULT_MODEL}.",
    )
    parser.add_argument("--language", help="Optional BCP-47 language hint, for example zh or en.")
    parser.add_argument(
        "--response-format",
        default="text",
        choices=("text", "json", "verbose_json", "srt", "vtt"),
        help="Transcription response format.",
    )
    parser.add_argument("--bitrate", default="24k", help="Compressed MP3 bitrate, default: 24k.")
    parser.add_argument(
        "--max-upload-mb",
        type=float,
        default=24.0,
        help="Local safety threshold before chunking, default: 24.0.",
    )
    parser.add_argument(
        "--chunk-minutes",
        type=float,
        default=20.0,
        help="Chunk length used when compressed audio exceeds max upload size.",
    )
    parser.add_argument("--cookies", help="Path to a Netscape-format cookies.txt file for restricted content.")
    parser.add_argument(
        "--cookies-from-browser",
        default=os.getenv(DEFAULT_COOKIES_BROWSER_ENV),
        help=(
            "Browser name for yt-dlp cookies, for example chrome, safari, firefox, or edge. "
            f"Can also be set with {DEFAULT_COOKIES_BROWSER_ENV}."
        ),
    )
    parser.add_argument("--keep-temp", action="store_true", help="Keep downloaded and compressed temp files.")
    parser.add_argument(
        "--prepare-only",
        action="store_true",
        help="Stop after local extraction/compression/chunking. Does not call Groq.",
    )
    return parser.parse_args()


def main() -> int:
    args = parse_args()
    if args.check:
        return check_environment()
    if not args.input:
        raise SystemExit(
            "Missing input. Example: python3 transcribe.py 'https://youtu.be/...' "
            "or python3 transcribe.py './video.mp4'"
        )

    OpenAI, yt_dlp = require_imports()
    if not shutil.which("ffmpeg") or not shutil.which("ffprobe"):
        raise SystemExit("Missing ffmpeg/ffprobe. Install on macOS with: brew install ffmpeg")

    api_key = os.getenv("GROQ_API_KEY")
    if not api_key and not args.prepare_only:
        raise SystemExit("Missing GROQ_API_KEY. Set it first: export GROQ_API_KEY='gsk_...'")

    client = OpenAI(api_key=api_key, base_url=DEFAULT_GROQ_BASE_URL) if api_key else None
    chunk_seconds = max(60, int(args.chunk_minutes * 60))

    temp_context = tempfile.TemporaryDirectory(prefix="hybrid-transcribe-")
    work_dir = Path(temp_context.name)
    try:
        source = get_source_media(
            yt_dlp,
            args.input,
            work_dir,
            cookies=args.cookies,
            cookies_from_browser=args.cookies_from_browser,
        )
        compressed = compress_audio(source, work_dir / "compressed_payload.mp3", bitrate=args.bitrate)
        compressed_size = file_size_mb(compressed)
        print(f">> Compressed size: {compressed_size:.2f} MB")

        max_upload_mb = args.max_upload_mb
        if compressed_size <= max_upload_mb:
            files = [compressed]
        else:
            files = chunk_audio(compressed, work_dir / "chunks", chunk_seconds=chunk_seconds)
            for chunk in files:
                if file_size_mb(chunk) > max_upload_mb:
                    raise RuntimeError(
                        f"{chunk.name} is {file_size_mb(chunk):.2f} MB. "
                        "Use a smaller --chunk-minutes value."
                    )

        if args.prepare_only:
            print(f">> Prepared {len(files)} upload file(s). Groq was not called.")
            for index, audio_path in enumerate(files, start=1):
                print(f">> Part {index}: {audio_path} ({file_size_mb(audio_path):.2f} MB)")
            if args.keep_temp:
                keep_path = Path.cwd() / ".transcribe-tmp"
                if keep_path.exists():
                    shutil.rmtree(keep_path)
                shutil.copytree(work_dir, keep_path)
                print(f">> Temp files kept at: {keep_path}")
            return 0

        print(f">> Stage 3/4: transcribing {len(files)} file(s) with Groq...")
        transcripts: list[str] = []
        for index, audio_path in enumerate(files, start=1):
            print(f">> Transcribing part {index}/{len(files)} ({file_size_mb(audio_path):.2f} MB)...")
            transcripts.append(
                transcribe_file(
                    client,
                    audio_path,
                    model=args.model,
                    language=args.language,
                    response_format=args.response_format,
                )
            )

        final_text = "\n\n".join(transcripts)
        write_or_print(final_text, args.output)
        print(">> Stage 4/4: done.")
        if args.keep_temp:
            keep_path = Path.cwd() / ".transcribe-tmp"
            if keep_path.exists():
                shutil.rmtree(keep_path)
            shutil.copytree(work_dir, keep_path)
            print(f">> Temp files kept at: {keep_path}")
    finally:
        temp_context.cleanup()

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
