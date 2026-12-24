#!/usr/bin/env python3
"""Hands-free Google Drive -> Full Engine Render -> YouTube Shorts pipeline.

Public-repository hygiene rules:
- All credentials and Drive folder IDs are read strictly from environment variables.
- Logs emit minimal, generic status codes only (no secrets, IDs, filenames, titles,
  descriptions, scripts, or raw tracebacks).
- Temporary artifacts live exclusively under work/ and are cleaned up on exit.
"""

from __future__ import annotations

import argparse
import base64
from concurrent.futures import ProcessPoolExecutor
import datetime as dt
import functools
import hashlib
import http.server
import io
import json
import math
import multiprocessing as mp
import os
import re
import shutil
import socketserver
import subprocess
import sys
import threading
import time
from pathlib import Path
from typing import Any

# ---------------------------------------------------------------------------
# Constants
# ---------------------------------------------------------------------------

WORK_DIR = Path("work").resolve()
JOB_DIR = WORK_DIR / "job"
FRAMES_DIR = WORK_DIR / "frames"
SEGMENTS_DIR = WORK_DIR / "segments"
OUTPUT_VIDEO = WORK_DIR / "final_short.mp4"
RAW_VIDEO = WORK_DIR / "video_only.mp4"
NORMALIZED_AUDIO = WORK_DIR / "audio_master.m4a"
ENGINES_DIR = Path(os.environ.get("ENGINES_DIR", ".engines")).resolve()

REQUIRED_ENV_VARS = (
    "YT_CLIENT_ID",
    "YT_CLIENT_SECRET",
    "YT_REFRESH_TOKEN",
    "GDRIVE_QUEUE_FOLDER_ID",
    "GDRIVE_DONE_FOLDER_ID",
    "GDRIVE_FAILED_FOLDER_ID",
)
OPTIONAL_ENV_VARS = (
    "GDRIVE_SERVICE_ACCOUNT_JSON",
)
DRIVE_SCOPE = "https://www.googleapis.com/auth/drive"

DRIVE_ID_RE = re.compile(r"^[A-Za-z0-9_-]{10,128}$")
SAFE_NAME_RE = re.compile(r"[^A-Za-z0-9._-]+")
ALLOWED_PRIVACY = {"private", "unlisted", "public"}
ALLOWED_ENGINE_BINS = {"python3", "node", "bash"}
ALLOWED_ENGINE_EXTS = {".py", ".js", ".mjs", ".cjs", ".sh"}
FORBIDDEN_CMD_FLAGS = {
    "-c",
    "-e",
    "-p",
    "-r",
    "-m",
    "--eval",
    "--exec",
    "--print",
    "--require",
    "--import",
    "--loader",
}

TARGET_WIDTH = 1080
TARGET_HEIGHT = 1920
DEFAULT_FPS = 30
MIN_OUTPUT_BYTES = 64 * 1024  # 64 KiB sanity floor
MAX_OUTPUT_BYTES = 256 * 1024 * 1024  # 256 MiB Shorts sanity cap
MAX_DOWNLOAD_BYTES = 2 * 1024 * 1024 * 1024  # 2 GiB safety limit
MAX_DOWNLOAD_FILES = 500
MAX_AUDIO_VIDEO_DRIFT = 0.15  # seconds
UPLOAD_CHUNK_BYTES = 8 * 1024 * 1024  # 8 MiB resumable upload chunks
RENDER_CMD_TIMEOUT_SEC = 1800
FFMPEG_TIMEOUT_SEC = 900

DRIVE_FOLDER_MIME = "application/vnd.google-apps.folder"
GOOGLE_APPS_PREFIX = "application/vnd.google-apps."


class PipelineError(Exception):
    """Structured pipeline error carrying a generic stage code."""

    def __init__(self, code: str, detail: str = "") -> None:
        super().__init__(detail or code)
        self.code = code
        self.detail = detail or code

    def __reduce__(self) -> tuple[type["PipelineError"], tuple[str, str]]:
        return (type(self), (self.code, self.detail))


def log_status(message: str) -> None:
    """Emit a single generic status token line safe for public CI logs."""
    safe = re.sub(r"[^a-zA-Z0-9_:=.,-]+", "_", message.strip())
    print(safe, flush=True)


# ---------------------------------------------------------------------------
# Secret Hygiene & Redaction
# ---------------------------------------------------------------------------

def _collect_redaction_literals() -> list[str]:
    literals: list[str] = []
    for var in (*REQUIRED_ENV_VARS, *OPTIONAL_ENV_VARS):
        val = os.environ.get(var, "")
        if val and len(val) >= 6:
            literals.append(val)

    raw_sa = os.environ.get("GDRIVE_SERVICE_ACCOUNT_JSON", "")
    if raw_sa:
        try:
            sa_obj = _parse_service_account_json(raw_sa)
            for key in (
                "private_key",
                "private_key_id",
                "client_email",
                "client_id",
                "project_id",
                "token_uri",
            ):
                val = sa_obj.get(key)
                if isinstance(val, str) and len(val) >= 6:
                    literals.append(val)
        except Exception:
            pass
    return sorted(set(literals), key=len, reverse=True)


def sanitize_text(text: str, max_len: int = 1200) -> str:
    """Strip any potential secrets, tokens, emails, or credentials before writing."""
    out = text or ""
    for literal in _collect_redaction_literals():
        out = out.replace(literal, "[REDACTED]")

    patterns = [
        (r"-----BEGIN [A-Z ]*PRIVATE KEY-----.*?-----END [A-Z ]*PRIVATE KEY-----", "[REDACTED_KEY]"),
        (r"ya29\.[A-Za-z0-9._-]+", "[REDACTED_TOKEN]"),
        (r"1//[A-Za-z0-9._-]+", "[REDACTED_REFRESH_TOKEN]"),
        (r"AIza[0-9A-Za-z_-]{20,}", "[REDACTED_API_KEY]"),
        (r"GOCSPX-[0-9A-Za-z_-]{10,}", "[REDACTED_CLIENT_SECRET]"),
        (r"(?i)(authorization|bearer)\s*[:=]?\s*[A-Za-z0-9._~+/=-]+", r"\1: [REDACTED]"),
        (r"(?i)(client_secret|refresh_token|access_token|id_token|api_key)\s*[\"']?\s*[:=]\s*[\"']?[^\"'\s,}]+", r"\1=[REDACTED]"),
        (r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}", "[REDACTED_EMAIL]"),
        (r"https?://[^\s]+\?[^\s]+", "[REDACTED_URL]"),
    ]
    for pat, repl in patterns:
        out = re.sub(pat, repl, out, flags=re.DOTALL)

    if len(out) > max_len:
        out = out[:max_len] + "...[truncated]"
    return out.strip()


def _parse_service_account_json(raw: str) -> dict[str, Any]:
    raw_stripped = raw.strip()
    if not raw_stripped:
        raise PipelineError("missing_service_account")
    try:
        obj = json.loads(raw_stripped)
    except json.JSONDecodeError:
        try:
            decoded = base64.b64decode(raw_stripped).decode("utf-8")
            obj = json.loads(decoded)
        except Exception as exc:
            raise PipelineError("invalid_service_account_json", "Service account JSON could not be parsed.") from exc
    if not isinstance(obj, dict) or obj.get("type") != "service_account":
        raise PipelineError("invalid_service_account_type", "Expected a service_account JSON payload.")
    return obj


def _require_drive_id(env_name: str) -> str:
    val = os.environ.get(env_name, "").strip()
    if not DRIVE_ID_RE.fullmatch(val):
        raise PipelineError(f"invalid_{env_name.lower()}", f"Environment variable {env_name} is missing or malformed.")
    return val


def _require_env(env_name: str) -> str:
    val = os.environ.get(env_name, "").strip()
    if not val:
        raise PipelineError(f"missing_{env_name.lower()}", f"Environment variable {env_name} is required.")
    return val


# ---------------------------------------------------------------------------
# Path & File Safety Helpers
# ---------------------------------------------------------------------------

def _safe_rel_component(name: str) -> str:
    cleaned = name.replace("\\", "/").strip().split("/")[-1]
    if cleaned in ("", ".", ".."):
        raise PipelineError("unsafe_job_path", "Rejected unsafe path component in job archive.")
    cleaned = SAFE_NAME_RE.sub("_", cleaned)
    if cleaned in ("", ".", ".."):
        raise PipelineError("unsafe_job_path", "Path component empty after sanitization.")
    return cleaned


def _ensure_within(candidate: Path, base: Path, code: str = "path_traversal_blocked") -> Path:
    resolved_base = base.resolve()
    resolved_candidate = candidate.resolve()
    if not resolved_candidate.is_relative_to(resolved_base):
        raise PipelineError(code, "Resolved path escapes allowed directory.")
    return resolved_candidate


# ---------------------------------------------------------------------------
# Google Drive API v3
# ---------------------------------------------------------------------------

def build_drive_service() -> Any:
    from google.auth.transport.requests import Request
    from google.oauth2 import service_account
    from google.oauth2.credentials import Credentials as OAuthCredentials
    from googleapiclient.discovery import build

    client_id = os.environ.get("YT_CLIENT_ID", "").strip()
    client_secret = os.environ.get("YT_CLIENT_SECRET", "").strip()
    refresh_token = os.environ.get("YT_REFRESH_TOKEN", "").strip()
    raw_sa = os.environ.get("GDRIVE_SERVICE_ACCOUNT_JSON", "").strip()

    if client_id and client_secret and refresh_token:
        try:
            oauth_creds = OAuthCredentials(
                token=None,
                refresh_token=refresh_token,
                token_uri="https://oauth2.googleapis.com/token",
                client_id=client_id,
                client_secret=client_secret,
                scopes=[DRIVE_SCOPE],
            )
            oauth_creds.refresh(Request())
            log_status("drive_auth_oauth")
            return build("drive", "v3", credentials=oauth_creds, cache_discovery=False)
        except Exception as exc:
            if not raw_sa:
                raise PipelineError(
                    "drive_oauth_failed",
                    "OAuth authentication for Google Drive failed.",
                ) from exc

    if raw_sa:
        sa_info = _parse_service_account_json(raw_sa)
        sa_creds = service_account.Credentials.from_service_account_info(
            sa_info,
            scopes=[DRIVE_SCOPE],
        )
        log_status("drive_auth_service_account")
        return build("drive", "v3", credentials=sa_creds, cache_discovery=False)

    raise PipelineError(
        "missing_drive_credentials",
        "Provide OAuth credentials (YT_CLIENT_ID, YT_CLIENT_SECRET, YT_REFRESH_TOKEN) or optional GDRIVE_SERVICE_ACCOUNT_JSON.",
    )


def find_oldest_pending_job(drive: Any, queue_folder_id: str) -> dict[str, str] | None:
    query = (
        f"'{queue_folder_id}' in parents "
        f"and mimeType = '{DRIVE_FOLDER_MIME}' "
        "and trashed = false"
    )
    resp = (
        drive.files()
        .list(
            q=query,
            orderBy="createdTime asc",
            pageSize=1,
            fields="files(id, createdTime)",
            supportsAllDrives=True,
            includeItemsFromAllDrives=True,
        )
        .execute()
    )
    files = resp.get("files", [])
    if not files:
        return None
    job_id = str(files[0]["id"])
    if not DRIVE_ID_RE.fullmatch(job_id):
        raise PipelineError("invalid_job_folder_id", "Job folder identifier failed validation.")
    return {"id": job_id}


def download_drive_folder(drive: Any, folder_id: str, dest_dir: Path) -> None:
    from googleapiclient.http import MediaIoBaseDownload

    dest_dir.mkdir(parents=True, exist_ok=True)
    state = {"bytes": 0, "files": 0}

    def _walk(current_folder_id: str, target_dir: Path) -> None:
        query = f"'{current_folder_id}' in parents and trashed = false"
        page_token: str | None = None
        while True:
            resp = (
                drive.files()
                .list(
                    q=query,
                    pageSize=100,
                    pageToken=page_token,
                    fields="nextPageToken, files(id, name, mimeType, size)",
                    supportsAllDrives=True,
                    includeItemsFromAllDrives=True,
                )
                .execute()
            )
            for item in resp.get("files", []):
                item_id = str(item.get("id", ""))
                mime = str(item.get("mimeType", ""))
                raw_name = str(item.get("name", ""))
                safe_name = _safe_rel_component(raw_name)
                if not DRIVE_ID_RE.fullmatch(item_id):
                    raise PipelineError("invalid_drive_item_id", "Drive item ID failed validation.")

                if mime == DRIVE_FOLDER_MIME:
                    sub_dir = _ensure_within(target_dir / safe_name, dest_dir)
                    sub_dir.mkdir(parents=True, exist_ok=True)
                    _walk(item_id, sub_dir)
                    continue

                if mime.startswith(GOOGLE_APPS_PREFIX):
                    continue

                state["files"] += 1
                if state["files"] > MAX_DOWNLOAD_FILES:
                    raise PipelineError("job_file_count_limit", "Job folder exceeds allowed file count.")

                declared_size = int(item.get("size") or 0)
                if state["bytes"] + declared_size > MAX_DOWNLOAD_BYTES:
                    raise PipelineError("job_size_limit", "Job folder exceeds maximum allowed download size.")

                out_path = _ensure_within(target_dir / safe_name, dest_dir)
                out_path.parent.mkdir(parents=True, exist_ok=True)

                request = drive.files().get_media(fileId=item_id, supportsAllDrives=True)
                with out_path.open("wb") as fh:
                    downloader = MediaIoBaseDownload(fh, request, chunksize=8 * 1024 * 1024)
                    done = False
                    while not done:
                        _, done = downloader.next_chunk()

                actual_size = out_path.stat().st_size
                state["bytes"] += actual_size
                if state["bytes"] > MAX_DOWNLOAD_BYTES:
                    raise PipelineError("job_size_limit", "Job download exceeded allowed byte limit.")

            page_token = resp.get("nextPageToken")
            if not page_token:
                break

    _walk(folder_id, dest_dir)


def move_job_folder(drive: Any, job_id: str, from_parent_id: str, to_parent_id: str) -> None:
    drive.files().update(
        fileId=job_id,
        addParents=to_parent_id,
        removeParents=from_parent_id,
        fields="id, parents",
        supportsAllDrives=True,
    ).execute()


def upload_text_artifact(drive: Any, folder_id: str, filename: str, content: str, mime_type: str) -> None:
    from googleapiclient.http import MediaIoBaseUpload

    buf = io.BytesIO(content.encode("utf-8"))
    media = MediaIoBaseUpload(buf, mimetype=mime_type, resumable=False)
    drive.files().create(
        body={"name": _safe_rel_component(filename), "parents": [folder_id]},
        media_body=media,
        fields="id",
        supportsAllDrives=True,
    ).execute()


# ---------------------------------------------------------------------------
# Metadata Validation & Audio Discovery
# ---------------------------------------------------------------------------

def load_and_validate_metadata(job_dir: Path) -> dict[str, Any]:
    meta_path = _ensure_within(job_dir / "metadata.json", job_dir)
    if not meta_path.is_file():
        raise PipelineError("missing_metadata_json", "Required metadata.json not found in job folder.")
    try:
        raw = json.loads(meta_path.read_text(encoding="utf-8"))
    except Exception as exc:
        raise PipelineError("invalid_metadata_json", "metadata.json is not valid JSON.") from exc

    if not isinstance(raw, dict):
        raise PipelineError("invalid_metadata_schema", "metadata.json must be a JSON object.")

    title = str(raw.get("title", "")).strip()
    if not title:
        raise PipelineError("missing_title", "metadata.json must include a non-empty title.")
    title = title[:100]

    description = str(raw.get("description", "")).strip()[:5000]

    raw_tags = raw.get("tags", [])
    tags: list[str] = []
    if isinstance(raw_tags, list):
        total_len = 0
        for t in raw_tags:
            tag = str(t).strip()[:100]
            if not tag:
                continue
            if total_len + len(tag) + (1 if tags else 0) > 480:
                break
            tags.append(tag)
            total_len += len(tag) + (1 if len(tags) > 1 else 0)

    privacy_raw = str(raw.get("privacyStatus") or "private").strip().lower()
    privacy = privacy_raw if privacy_raw in ALLOWED_PRIVACY else "private"

    engine = str(raw.get("engine") or "playwright").strip()[:64]
    width = int(raw.get("width") or TARGET_WIDTH)
    height = int(raw.get("height") or TARGET_HEIGHT)
    fps = float(raw.get("fps") or DEFAULT_FPS)

    if width != TARGET_WIDTH or height != TARGET_HEIGHT:
        raise PipelineError("invalid_dimensions", "Shorts pipeline requires exact 1080x1920 dimensions.")
    if not (1.0 <= fps <= 60.0):
        raise PipelineError("invalid_fps", "FPS must be between 1 and 60.")

    duration_raw = raw.get("duration")
    duration: float | None = None
    if duration_raw is not None:
        duration = float(duration_raw)
        if not (0.5 <= duration <= 180.0):
            raise PipelineError("invalid_duration", "Shorts duration must be between 0.5 and 180 seconds.")

    motion_blur = bool(raw.get("motionBlur", False))
    shutter_angle = float(raw.get("shutterAngle", 180.0 if motion_blur else 0.0))
    if not (0.0 <= shutter_angle <= 360.0):
        shutter_angle = 180.0 if motion_blur else 0.0
    subframes_raw = int(raw.get("subframes") or (4 if motion_blur else 1))
    subframes = max(1, min(8, subframes_raw))
    if subframes == 1:
        shutter_angle = 0.0

    category_id = str(raw.get("categoryId") or "22").strip()
    if not re.fullmatch(r"\d{1,3}", category_id):
        category_id = "22"

    return {
        "title": title,
        "description": description,
        "tags": tags,
        "privacyStatus": privacy,
        "categoryId": category_id,
        "madeForKids": bool(raw.get("madeForKids", False)),
        "engine": engine,
        "width": width,
        "height": height,
        "fps": fps,
        "duration": duration,
        "motionBlur": motion_blur or subframes > 1,
        "shutterAngle": shutter_angle,
        "subframes": subframes,
    }


def find_master_audio(job_dir: Path) -> Path:
    candidates = ("mix_master.wav", "mix_master.mp3")
    for name in candidates:
        p = _ensure_within(job_dir / name, job_dir)
        if p.is_file() and p.stat().st_size > 0:
            return p
    for child in sorted(job_dir.iterdir()):
        if child.is_file() and child.name.lower() in candidates and child.stat().st_size > 0:
            return _ensure_within(child, job_dir)
    raise PipelineError("missing_master_audio", "Expected mix_master.wav or mix_master.mp3 in job folder.")


# ---------------------------------------------------------------------------
# Subprocess & FFmpeg Helpers
# ---------------------------------------------------------------------------

def _run_cmd(cmd: list[str], *, timeout: int = FFMPEG_TIMEOUT_SEC, env: dict[str, str] | None = None) -> subprocess.CompletedProcess[str]:
    try:
        return subprocess.run(
            cmd,
            shell=False,
            check=False,
            capture_output=True,
            text=True,
            timeout=timeout,
            env=env,
        )
    except subprocess.TimeoutExpired as exc:
        raise PipelineError("command_timeout", "Subprocess exceeded allowed execution timeout.") from exc


def _sanitized_engine_env() -> dict[str, str]:
    """Return a minimal env stripped of all Drive/YouTube credentials for engine execution."""
    allowed_keys = ("PATH", "HOME", "LANG", "LC_ALL", "TMPDIR", "NODE_PATH", "PYTHONPATH")
    env = {k: os.environ[k] for k in allowed_keys if k in os.environ}
    env["ENGINES_DIR"] = str(ENGINES_DIR)
    env["PYTHONUNBUFFERED"] = "1"
    return env


def ffprobe_json(media_path: Path) -> dict[str, Any]:
    proc = _run_cmd(
        [
            "ffprobe",
            "-v",
            "error",
            "-print_format",
            "json",
            "-show_format",
            "-show_streams",
            str(media_path),
        ],
        timeout=60,
    )
    if proc.returncode != 0:
        raise PipelineError("ffprobe_failed", sanitize_text(proc.stderr))
    try:
        return json.loads(proc.stdout)
    except json.JSONDecodeError as exc:
        raise PipelineError("ffprobe_parse_failed", "Unable to parse ffprobe output.") from exc


def _parse_fps(rate_str: str) -> float:
    if not rate_str or rate_str == "0/0":
        return 0.0
    if "/" in rate_str:
        num, den = rate_str.split("/", 1)
        den_f = float(den)
        return float(num) / den_f if den_f else 0.0
    return float(rate_str)


def probe_duration(media_path: Path) -> float:
    data = ffprobe_json(media_path)
    dur_str = data.get("format", {}).get("duration")
    if dur_str is not None:
        return float(dur_str)
    for stream in data.get("streams", []):
        s_dur = stream.get("duration")
        if s_dur is not None:
            return float(s_dur)
    raise PipelineError("duration_probe_failed", "Could not determine media duration.")


# ---------------------------------------------------------------------------
# Optional Whitelisted Engine render_cmd Execution
# ---------------------------------------------------------------------------

def try_run_whitelisted_render_cmd(job_dir: Path, meta: dict[str, Any], output_path: Path) -> bool:
    job_json_path = _ensure_within(job_dir / "job.json", job_dir)
    if not job_json_path.is_file():
        return False

    try:
        job_cfg = json.loads(job_json_path.read_text(encoding="utf-8"))
    except Exception as exc:
        raise PipelineError("invalid_job_json", "job.json is not valid JSON.") from exc

    if not isinstance(job_cfg, dict) or "render_cmd" not in job_cfg or not job_cfg["render_cmd"]:
        return False

    raw_cmd = job_cfg["render_cmd"]
    if not isinstance(raw_cmd, list) or len(raw_cmd) < 2 or not all(isinstance(x, str) for x in raw_cmd):
        raise PipelineError("invalid_render_cmd", "render_cmd must be a list of strings with an engine entrypoint.")

    binary = Path(raw_cmd[0]).name
    if binary not in ALLOWED_ENGINE_BINS or raw_cmd[0] != binary:
        raise PipelineError("disallowed_render_bin", "render_cmd interpreter is not in the allowlist.")

    entrypoint_raw = raw_cmd[1]
    if entrypoint_raw in FORBIDDEN_CMD_FLAGS or entrypoint_raw.startswith("-") or Path(entrypoint_raw).is_absolute():
        raise PipelineError("disallowed_render_flag", "render_cmd must specify a relative engine script path inside .engines/.")

    entrypoint_path = _ensure_within((Path.cwd() / entrypoint_raw), ENGINES_DIR, code="disallowed_engine_path")
    if entrypoint_path.is_symlink() or not entrypoint_path.is_file():
        raise PipelineError("invalid_engine_entrypoint", "Engine entrypoint must be a regular file inside .engines/.")
    if entrypoint_path.suffix.lower() not in ALLOWED_ENGINE_EXTS:
        raise PipelineError("disallowed_engine_extension", "Engine entrypoint extension is not allowed.")

    replacements = {
        "{job_dir}": str(job_dir),
        "{output}": str(output_path),
        "{width}": str(meta["width"]),
        "{height}": str(meta["height"]),
        "{fps}": str(meta["fps"]),
        "{duration}": str(meta["duration"]),
    }

    safe_args: list[str] = []
    for arg in raw_cmd[2:]:
        if arg in FORBIDDEN_CMD_FLAGS:
            raise PipelineError("disallowed_render_flag", "Unsafe interpreter flag rejected.")
        if any(ch in arg for ch in (";", "|", "&", "`", "$(", "\n", "\r")):
            raise PipelineError("disallowed_render_arg", "Unsafe character rejected in render_cmd argument.")
        replaced = arg
        for token, val in replacements.items():
            replaced = replaced.replace(token, val)
        safe_args.append(replaced)

    resolved_bin = shutil.which(binary)
    if not resolved_bin:
        raise PipelineError("render_bin_missing", "Requested engine runtime is unavailable.")

    final_cmd = [resolved_bin, str(entrypoint_path), *safe_args]
    proc = _run_cmd(final_cmd, timeout=RENDER_CMD_TIMEOUT_SEC, env=_sanitized_engine_env())
    if proc.returncode != 0:
        raise PipelineError("engine_render_failed", sanitize_text(proc.stderr or proc.stdout))

    if not output_path.is_file() or output_path.stat().st_size == 0:
        alt_output = _ensure_within(job_dir / "video_only.mp4", job_dir)
        if alt_output.is_file() and alt_output.stat().st_size > 0:
            shutil.copy2(alt_output, output_path)
        else:
            raise PipelineError("engine_output_missing", "Whitelisted engine command did not produce output video.")
    return True


# ---------------------------------------------------------------------------
# Confined Local Static Server for Playwright Rendering
# ---------------------------------------------------------------------------

class _SilentStaticHandler(http.server.SimpleHTTPRequestHandler):
    def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
        return

    def list_directory(self, path: str | os.PathLike[str]) -> io.BytesIO | None:
        self.send_error(403, "Forbidden")
        return None

    def translate_path(self, path: str) -> str:
        translated = super().translate_path(path)
        root = Path(self.directory).resolve()
        candidate = Path(translated).resolve()
        if not candidate.is_relative_to(root):
            return str(root / "__forbidden__")
        return str(candidate)


class _LocalJobServer:
    def __init__(self, root_dir: Path) -> None:
        self._root_dir = root_dir.resolve()
        self._httpd: socketserver.TCPServer | None = None
        self._thread: threading.Thread | None = None
        self.port = 0

    def __enter__(self) -> "_LocalJobServer":
        handler = functools.partial(_SilentStaticHandler, directory=str(self._root_dir))
        self._httpd = socketserver.TCPServer(("127.0.0.1", 0), handler)
        self._httpd.allow_reuse_address = True
        self.port = self._httpd.server_address[1]
        self._thread = threading.Thread(target=self._httpd.serve_forever, daemon=True)
        self._thread.start()
        return self

    def __exit__(self, exc_type: Any, exc: Any, tb: Any) -> None:
        if self._httpd is not None:
            self._httpd.shutdown()
            self._httpd.server_close()


# ---------------------------------------------------------------------------
# Parallel Playwright Frame-by-Frame Renderer (with optional 180° shutter blur)
# ---------------------------------------------------------------------------

_VIRTUAL_CLOCK_SCRIPT = r"""
(() => {
  let __virtualTimeMs = 0;
  let __nextRafId = 1;
  const __rafQueue = new Map();

  const origPerfNow = performance.now.bind(performance);
  const origDateNow = Date.now.bind(Date);
  const origRaf = window.requestAnimationFrame.bind(window);
  const origCancelRaf = window.cancelAnimationFrame.bind(window);

  window.__pipelineClockActive = true;

  performance.now = () => __virtualTimeMs;
  Date.now = () => Math.floor(__virtualTimeMs);

  window.requestAnimationFrame = (cb) => {
    const id = __nextRafId++;
    __rafQueue.set(id, cb);
    return id;
  };
  window.cancelAnimationFrame = (id) => {
    __rafQueue.delete(id);
  };

  window.__detectSeekHook = () => {
    const candidates = ["__seek", "seek", "__setTime", "renderFrame", "__render"];
    for (const name of candidates) {
      if (typeof window[name] === "function") {
        return name;
      }
    }
    return null;
  };

  window.__pipelineAdvanceTo = async (tSec) => {
    __virtualTimeMs = Math.max(0, tSec * 1000);

    const hookName = window.__detectSeekHook();
    if (!hookName) {
      throw new Error("missing_seek_hook");
    }

    await window[hookName](tSec);

    // Deterministically step CSS / Web Animations API timelines
    if (typeof document.getAnimations === "function") {
      for (const anim of document.getAnimations()) {
        try {
          anim.pause();
          anim.currentTime = __virtualTimeMs;
        } catch (_) {}
      }
    }

    // Flush one animation frame wave using the exact virtual timestamp
    const pending = Array.from(__rafQueue.values());
    __rafQueue.clear();
    for (const cb of pending) {
      try {
        cb(__virtualTimeMs);
      } catch (_) {}
    }
  };

  window.__restoreClock = () => {
    performance.now = origPerfNow;
    Date.now = origDateNow;
    window.requestAnimationFrame = origRaf;
    window.cancelAnimationFrame = origCancelRaf;
  };
})();
"""


def _render_worker_shard(args: dict[str, Any]) -> int:
    from playwright.sync_api import sync_playwright

    start_frame: int = args["start_frame"]
    end_frame: int = args["end_frame"]
    fps: float = args["fps"]
    duration: float = args["duration"]
    width: int = args["width"]
    height: int = args["height"]
    subframes: int = args["subframes"]
    shutter_angle: float = args["shutter_angle"]
    page_url: str = args["page_url"]
    frames_dir = Path(args["frames_dir"])

    shutter_sec = (shutter_angle / 360.0) / fps if (subframes > 1 and shutter_angle > 0.0) else 0.0
    use_motion_blur = subframes > 1 and shutter_sec > 0.0

    with sync_playwright() as p:
        browser = p.chromium.launch(
            headless=True,
            args=[
                "--no-sandbox",
                "--disable-dev-shm-usage",
                "--disable-background-timer-throttling",
            ],
        )
        try:
            context = browser.new_context(
                viewport={"width": width, "height": height},
                device_scale_factor=1,
            )
            page = context.new_page()
            page.add_init_script(_VIRTUAL_CLOCK_SCRIPT)
            page.goto(page_url, wait_until="load", timeout=60000)
            page.wait_for_timeout(300)

            seek_hook = page.evaluate("() => window.__detectSeekHook()")
            if not seek_hook:
                raise PipelineError(
                    "missing_seek_hook",
                    "comp.html must expose window.__seek(t), window.seek(t), window.__setTime(t), window.renderFrame(t), or window.__render(t).",
                )

            use_direct_seek = seek_hook == "__seek"

            if use_motion_blur:
                import numpy as np
                from PIL import Image

            for frame_idx in range(start_frame, end_frame):
                base_t = frame_idx / fps
                frame_path = frames_dir / f"frame_{frame_idx:05d}.jpg"

                if not use_motion_blur:
                    if use_direct_seek:
                        page.evaluate(f"window.__seek({base_t:.8f})")
                    else:
                        page.evaluate("async (t) => window.__pipelineAdvanceTo(t)", base_t)
                    page.screenshot(path=str(frame_path), type="jpeg", quality=92)
                else:
                    acc: Any = None
                    for sub_idx in range(subframes):
                        offset = ((sub_idx + 0.5) / subframes - 0.5) * shutter_sec
                        sub_t = min(max(0.0, base_t + offset), duration)
                        if use_direct_seek:
                            page.evaluate(f"window.__seek({sub_t:.8f})")
                        else:
                            page.evaluate("async (t) => window.__pipelineAdvanceTo(t)", sub_t)
                        raw_sub = page.screenshot(type="jpeg", quality=92)
                        arr = np.asarray(Image.open(io.BytesIO(raw_sub)).convert("RGB"), dtype=np.float32)
                        acc = arr if acc is None else (acc + arr)
                    blended = np.clip(acc / float(subframes), 0.0, 255.0).astype(np.uint8)
                    Image.fromarray(blended, mode="RGB").save(frame_path, format="JPEG", quality=92)
        finally:
            browser.close()

    return end_frame - start_frame


def render_comp_html_frames(
    job_dir: Path,
    meta: dict[str, Any],
    frames_dir: Path,
    workers: int,
) -> int:
    comp_html = _ensure_within(job_dir / "comp.html", job_dir)
    if not comp_html.is_file():
        raise PipelineError("missing_comp_html", "Expected comp.html in job folder.")

    fps = float(meta["fps"])
    duration = float(meta["duration"])
    total_frames = max(1, int(math.ceil(duration * fps)))
    worker_count = max(1, min(workers, total_frames, 8))

    if frames_dir.exists():
        shutil.rmtree(frames_dir, ignore_errors=True)
    frames_dir.mkdir(parents=True, exist_ok=True)

    with _LocalJobServer(job_dir) as server:
        page_url = f"http://127.0.0.1:{server.port}/comp.html"
        base_chunk = total_frames // worker_count
        remainder = total_frames % worker_count

        tasks: list[dict[str, Any]] = []
        cursor = 0
        for idx in range(worker_count):
            count = base_chunk + (1 if idx < remainder else 0)
            if count <= 0:
                continue
            tasks.append(
                {
                    "start_frame": cursor,
                    "end_frame": cursor + count,
                    "fps": fps,
                    "duration": duration,
                    "width": meta["width"],
                    "height": meta["height"],
                    "subframes": meta["subframes"],
                    "shutter_angle": meta["shutterAngle"],
                    "page_url": page_url,
                    "frames_dir": str(frames_dir),
                }
            )
            cursor += count

        if len(tasks) == 1:
            _render_worker_shard(tasks[0])
        else:
            with ProcessPoolExecutor(
                max_workers=len(tasks),
                mp_context=mp.get_context("spawn"),
            ) as executor:
                list(executor.map(_render_worker_shard, tasks))

    return total_frames


def mux_frames_with_audio(frames_dir: Path, audio_in: Path, output_path: Path, fps: float) -> None:
    proc = _run_cmd(
        [
            "ffmpeg",
            "-y",
            "-v",
            "error",
            "-framerate",
            f"{fps:.6f}",
            "-start_number",
            "0",
            "-i",
            str(frames_dir / "frame_%05d.jpg"),
            "-i",
            str(audio_in),
            "-vf",
            "scale=in_range=full:out_range=tv,format=yuv420p",
            "-c:v",
            "libx264",
            "-preset",
            "faster",
            "-crf",
            "18",
            "-pix_fmt",
            "yuv420p",
            "-color_range",
            "tv",
            "-movflags",
            "+faststart",
            "-c:a",
            "aac",
            "-b:a",
            "192k",
            "-ar",
            "48000",
            "-ac",
            "2",
            "-shortest",
            str(output_path),
        ],
        timeout=FFMPEG_TIMEOUT_SEC,
    )
    if proc.returncode != 0:
        raise PipelineError("video_encode_failed", sanitize_text(proc.stderr))


def render_comp_html_parallel(
    job_dir: Path,
    meta: dict[str, Any],
    output_path: Path,
    workers: int,
) -> None:
    fps = float(meta["fps"])
    duration = float(meta["duration"])
    render_comp_html_frames(job_dir, meta, FRAMES_DIR, workers=workers)
    proc = _run_cmd(
        [
            "ffmpeg",
            "-y",
            "-v",
            "error",
            "-framerate",
            f"{fps:.6f}",
            "-start_number",
            "0",
            "-i",
            str(FRAMES_DIR / "frame_%05d.jpg"),
            "-an",
            "-vf",
            "scale=in_range=full:out_range=tv,format=yuv420p",
            "-c:v",
            "libx264",
            "-preset",
            "faster",
            "-crf",
            "18",
            "-pix_fmt",
            "yuv420p",
            "-color_range",
            "tv",
            "-t",
            f"{duration:.6f}",
            "-movflags",
            "+faststart",
            str(output_path),
        ],
        timeout=FFMPEG_TIMEOUT_SEC,
    )
    if proc.returncode != 0:
        raise PipelineError("video_encode_failed", sanitize_text(proc.stderr))


# ---------------------------------------------------------------------------
# Audio Loudness Normalization (-14 LUFS, TP <= -1 dBFS) & Mux
# ---------------------------------------------------------------------------

def normalize_audio_lufs(audio_in: Path, audio_out: Path, target_duration: float) -> None:
    measure_proc = _run_cmd(
        [
            "ffmpeg",
            "-y",
            "-i",
            str(audio_in),
            "-af",
            "loudnorm=I=-14:TP=-1.0:LRA=11:print_format=json",
            "-f",
            "null",
            "-",
        ],
        timeout=300,
    )

    filter_expr = "loudnorm=I=-14:TP=-1.0:LRA=11"
    if measure_proc.returncode == 0 and measure_proc.stderr:
        match = re.search(r"\{\s*\"input_i\"[\s\S]*?\}", measure_proc.stderr)
        if match:
            try:
                stats = json.loads(match.group(0))
                input_i = float(stats["input_i"])
                input_tp = float(stats["input_tp"])
                input_lra = float(stats["input_lra"])
                input_thresh = float(stats["input_thresh"])
                target_offset = float(stats["target_offset"])
                if all(math.isfinite(v) for v in (input_i, input_tp, input_lra, input_thresh, target_offset)):
                    filter_expr = (
                        f"loudnorm=I=-14:TP=-1.0:LRA=11:"
                        f"measured_I={input_i:.2f}:measured_TP={input_tp:.2f}:"
                        f"measured_LRA={input_lra:.2f}:measured_thresh={input_thresh:.2f}:"
                        f"offset={target_offset:.2f}:linear=true"
                    )
            except Exception:
                pass

    proc = _run_cmd(
        [
            "ffmpeg",
            "-y",
            "-v",
            "error",
            "-i",
            str(audio_in),
            "-af",
            f"{filter_expr},aresample=48000:async=1,apad",
            "-t",
            f"{target_duration:.6f}",
            "-c:a",
            "aac",
            "-b:a",
            "192k",
            "-ar",
            "48000",
            "-ac",
            "2",
            str(audio_out),
        ],
        timeout=300,
    )
    if proc.returncode != 0:
        raise PipelineError("audio_normalize_failed", sanitize_text(proc.stderr))


def mux_video_and_audio(video_in: Path, audio_in: Path, output_path: Path, target_duration: float) -> None:
    proc = _run_cmd(
        [
            "ffmpeg",
            "-y",
            "-v",
            "error",
            "-i",
            str(video_in),
            "-i",
            str(audio_in),
            "-map",
            "0:v:0",
            "-map",
            "1:a:0",
            "-c:v",
            "copy",
            "-c:a",
            "copy",
            "-t",
            f"{target_duration:.6f}",
            "-movflags",
            "+faststart",
            str(output_path),
        ],
        timeout=300,
    )
    if proc.returncode != 0:
        raise PipelineError("mux_failed", sanitize_text(proc.stderr))


# ---------------------------------------------------------------------------
# Strict QA Gate (Blocks Upload on Any Failure)
# ---------------------------------------------------------------------------

def run_qa_gate(video_path: Path, expected_width: int, expected_height: int, expected_fps: float, expected_duration: float) -> dict[str, Any]:
    if not video_path.is_file():
        raise PipelineError("qa_missing_output", "Rendered output file is missing.")

    size_bytes = video_path.stat().st_size
    if size_bytes < MIN_OUTPUT_BYTES or size_bytes > MAX_OUTPUT_BYTES:
        raise PipelineError("qa_invalid_size", "Output file size is outside safe bounds.")

    probe = ffprobe_json(video_path)
    streams = probe.get("streams", [])
    v_streams = [s for s in streams if s.get("codec_type") == "video"]
    a_streams = [s for s in streams if s.get("codec_type") == "audio"]

    if len(v_streams) != 1 or len(a_streams) != 1:
        raise PipelineError("qa_invalid_streams", "Output must contain exactly one video and one audio stream.")

    vs = v_streams[0]
    aus = a_streams[0]

    if vs.get("codec_name") != "h264":
        raise PipelineError("qa_invalid_video_codec", "Video stream codec must be H.264.")
    if vs.get("pix_fmt") not in ("yuv420p", "yuvj420p"):
        raise PipelineError("qa_invalid_pix_fmt", "Video pixel format must be yuv420p or yuvj420p.")
    if int(vs.get("width") or 0) != expected_width or int(vs.get("height") or 0) != expected_height:
        raise PipelineError("qa_invalid_resolution", "Video resolution must match 1080x1920.")

    actual_fps = _parse_fps(str(vs.get("avg_frame_rate") or vs.get("r_frame_rate") or "0/0"))
    if abs(actual_fps - expected_fps) > 0.05:
        raise PipelineError("qa_invalid_fps", "Video frame rate does not match expected fps.")

    if aus.get("codec_name") != "aac":
        raise PipelineError("qa_invalid_audio_codec", "Audio stream codec must be AAC.")
    if str(aus.get("sample_rate") or "") != "48000" or int(aus.get("channels") or 0) != 2:
        raise PipelineError("qa_invalid_audio_format", "Audio stream must be 48 kHz stereo AAC.")

    fmt_dur = float(probe.get("format", {}).get("duration") or 0.0)
    v_dur = float(vs.get("duration") or fmt_dur)
    a_dur = float(aus.get("duration") or fmt_dur)

    if v_dur <= 0.0 or a_dur <= 0.0:
        raise PipelineError("qa_invalid_duration", "Audio or video stream duration is invalid.")
    if abs(v_dur - a_dur) > MAX_AUDIO_VIDEO_DRIFT:
        raise PipelineError("qa_av_sync_drift", "Audio and video duration mismatch exceeds 0.15s.")
    if abs(v_dur - expected_duration) > 0.25:
        raise PipelineError("qa_duration_mismatch", "Output duration does not match expected duration.")

    decode_proc = _run_cmd(
        ["ffmpeg", "-v", "error", "-i", str(video_path), "-f", "null", "-"],
        timeout=300,
    )
    if decode_proc.returncode != 0 or decode_proc.stderr.strip():
        raise PipelineError("qa_decode_error", sanitize_text(decode_proc.stderr or "Non-zero decode exit."))

    return {
        "duration_seconds": round(v_dur, 3),
        "fps": round(actual_fps, 3),
        "width": expected_width,
        "height": expected_height,
        "size_bytes": size_bytes,
    }


def _extract_frame_rgb24(video_path: Path, timestamp_sec: float) -> bytes:
    cmd = [
        "ffmpeg",
        "-y",
        "-v",
        "error",
        "-ss",
        f"{max(0.0, timestamp_sec):.3f}",
        "-i",
        str(video_path),
        "-frames:v",
        "1",
        "-vf",
        "scale=270:480",
        "-f",
        "rawvideo",
        "-pix_fmt",
        "rgb24",
        "-",
    ]
    try:
        proc = subprocess.run(cmd, shell=False, check=False, capture_output=True, timeout=30)
    except subprocess.TimeoutExpired as exc:
        raise PipelineError("qa_motion_extract_timeout", "Motion QA frame extraction timed out.") from exc

    if proc.returncode != 0 or not proc.stdout:
        raise PipelineError("qa_motion_extract_failed", "Unable to extract frame for motion QA check.")
    return proc.stdout


def _mean_abs_pixel_diff(frame_a: bytes, frame_b: bytes) -> float:
    n = min(len(frame_a), len(frame_b))
    if n == 0:
        return 0.0
    try:
        import numpy as np

        arr_a = np.frombuffer(frame_a[:n], dtype=np.uint8).astype(np.int16)
        arr_b = np.frombuffer(frame_b[:n], dtype=np.uint8).astype(np.int16)
        return float(np.mean(np.abs(arr_a - arr_b)))
    except ImportError:
        step = max(1, n // 20000)
        total = 0
        count = 0
        for idx in range(0, n, step):
            total += abs(frame_a[idx] - frame_b[idx])
            count += 1
        return total / float(count) if count else 0.0


def run_motion_qa_gate(video_path: Path, duration: float, min_mean_abs_diff: float = 0.5) -> dict[str, Any]:
    """Fail with error:static_video_detected if sampled frames are frozen."""
    if duration >= 12.2:
        raw_points = [0.5, 5.0, 12.0]
    else:
        max_t = max(0.0, duration - 0.1)
        raw_points = [
            min(0.5, max_t * 0.1),
            min(5.0, max_t * 0.5),
            min(12.0, max_t),
        ]

    sample_times: list[float] = []
    for pt in raw_points:
        clamped = round(max(0.0, min(pt, max(0.0, duration - 0.05))), 3)
        if not any(abs(clamped - existing) < 0.05 for existing in sample_times):
            sample_times.append(clamped)

    if len(sample_times) < 2:
        raise PipelineError("qa_motion_extract_failed", "Video too short to compare distinct timestamps.")

    frames = [_extract_frame_rgb24(video_path, ts) for ts in sample_times]
    hashes = [hashlib.sha256(buf).hexdigest() for buf in frames]

    max_diff = 0.0
    for i in range(len(frames)):
        for j in range(i + 1, len(frames)):
            diff = _mean_abs_pixel_diff(frames[i], frames[j])
            if diff > max_diff:
                max_diff = diff

    if len(set(hashes)) == 1 or max_diff < min_mean_abs_diff:
        raise PipelineError(
            "static_video_detected",
            "Rendered video appears frozen across sampled motion QA timestamps.",
        )

    return {"motion_qa": "passed"}


# ---------------------------------------------------------------------------
# YouTube Data API v3 Resumable Upload
# ---------------------------------------------------------------------------

def refresh_youtube_access_token() -> str:
    import requests

    client_id = _require_env("YT_CLIENT_ID")
    client_secret = _require_env("YT_CLIENT_SECRET")
    refresh_token = _require_env("YT_REFRESH_TOKEN")

    resp = requests.post(
        "https://oauth2.googleapis.com/token",
        data={
            "client_id": client_id,
            "client_secret": client_secret,
            "refresh_token": refresh_token,
            "grant_type": "refresh_token",
        },
        timeout=30,
    )
    if resp.status_code != 200:
        raise PipelineError("yt_token_refresh_failed", f"OAuth token refresh returned HTTP {resp.status_code}.")
    token = resp.json().get("access_token")
    if not token:
        raise PipelineError("yt_token_missing", "OAuth refresh response did not contain an access token.")
    return str(token)


def upload_to_youtube(video_path: Path, meta: dict[str, Any], access_token: str) -> str:
    import requests

    file_size = video_path.stat().st_size
    body = {
        "snippet": {
            "title": meta["title"],
            "description": meta["description"],
            "tags": meta["tags"],
            "categoryId": meta["categoryId"],
        },
        "status": {
            "privacyStatus": meta["privacyStatus"],
            "selfDeclaredMadeForKids": meta["madeForKids"],
        },
    }

    init_resp = requests.post(
        "https://www.googleapis.com/upload/youtube/v3/videos",
        params={"uploadType": "resumable", "part": "snippet,status"},
        headers={
            "Authorization": f"Bearer {access_token}",
            "Content-Type": "application/json; charset=UTF-8",
            "X-Upload-Content-Length": str(file_size),
            "X-Upload-Content-Type": "video/mp4",
        },
        json=body,
        timeout=60,
    )
    if init_resp.status_code not in (200, 201):
        raise PipelineError("yt_upload_init_failed", f"Upload session init returned HTTP {init_resp.status_code}.")

    upload_url = init_resp.headers.get("Location")
    if not upload_url or not upload_url.startswith("https://"):
        raise PipelineError("yt_upload_location_missing", "Resumable upload Location header missing or invalid.")

    offset = 0
    retries = 0
    max_retries = 5

    with video_path.open("rb") as fh:
        while offset < file_size:
            fh.seek(offset)
            chunk = fh.read(UPLOAD_CHUNK_BYTES)
            if not chunk:
                break
            end = offset + len(chunk) - 1
            headers = {
                "Authorization": f"Bearer {access_token}",
                "Content-Length": str(len(chunk)),
                "Content-Type": "video/mp4",
                "Content-Range": f"bytes {offset}-{end}/{file_size}",
            }
            try:
                put_resp = requests.put(upload_url, headers=headers, data=chunk, timeout=180)
            except requests.RequestException as exc:
                retries += 1
                if retries > max_retries:
                    raise PipelineError("yt_upload_network_failed", "Resumable upload exhausted network retries.") from exc
                time.sleep(min(2 ** retries, 30))
                continue

            if put_resp.status_code in (200, 201):
                video_id = str(put_resp.json().get("id", "")).strip()
                if not video_id:
                    raise PipelineError("yt_video_id_missing", "Upload completed without a YouTube video ID.")
                return video_id

            if put_resp.status_code == 308:
                retries = 0
                range_hdr = put_resp.headers.get("Range", "")
                m = re.search(r"bytes=0-(\d+)", range_hdr)
                offset = (int(m.group(1)) + 1) if m else (end + 1)
                continue

            if put_resp.status_code in (429, 500, 502, 503, 504):
                retries += 1
                if retries > max_retries:
                    raise PipelineError("yt_upload_server_failed", f"Upload exhausted retries (HTTP {put_resp.status_code}).")
                time.sleep(min(2 ** retries, 30))
                continue

            raise PipelineError("yt_upload_rejected", f"YouTube upload rejected with HTTP {put_resp.status_code}.")

    raise PipelineError("yt_upload_incomplete", "Upload stream ended before completion.")


# ---------------------------------------------------------------------------
# Main Orchestration
# ---------------------------------------------------------------------------

def _reset_work_dir() -> None:
    if WORK_DIR.exists():
        shutil.rmtree(WORK_DIR, ignore_errors=True)
    WORK_DIR.mkdir(parents=True, exist_ok=True)
    JOB_DIR.mkdir(parents=True, exist_ok=True)


def _validate_only(workers: int) -> int:
    missing = [name for name in REQUIRED_ENV_VARS if not os.environ.get(name, "").strip()]
    sa_configured = bool(os.environ.get("GDRIVE_SERVICE_ACCOUNT_JSON", "").strip())
    print(
        json.dumps(
            {
                "workers": workers,
                "missing_env_count": len(missing),
                "optional_service_account_present": sa_configured,
                "ffmpeg_present": bool(shutil.which("ffmpeg")),
            }
        )
    )
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description="Automated 9:16 Shorts render and upload pipeline.")
    parser.add_argument("--workers", type=int, default=4, help="Parallel Chromium render workers (1-8).")
    parser.add_argument("--validate-only", action="store_true", help="Validate runtime dependencies without touching APIs.")
    args = parser.parse_args()

    workers = max(1, min(8, int(args.workers)))
    if args.validate_only:
        return _validate_only(workers)

    try:
        queue_folder_id = _require_drive_id("GDRIVE_QUEUE_FOLDER_ID")
        done_folder_id = _require_drive_id("GDRIVE_DONE_FOLDER_ID")
        failed_folder_id = _require_drive_id("GDRIVE_FAILED_FOLDER_ID")

        drive = build_drive_service()
        job = find_oldest_pending_job(drive, queue_folder_id)
    except PipelineError as exc:
        log_status(f"error:{exc.code}")
        return 1
    except Exception:
        log_status("error:startup_failed")
        return 1

    if job is None:
        log_status("no_pending_jobs")
        return 0

    job_id = job["id"]
    log_status("job_found")

    try:
        _reset_work_dir()
        download_drive_folder(drive, job_id, JOB_DIR)
        log_status("download_complete")

        meta = load_and_validate_metadata(JOB_DIR)
        master_audio = find_master_audio(JOB_DIR)
        audio_duration = probe_duration(master_audio)
        if meta["duration"] is None:
            meta["duration"] = audio_duration
        else:
            if abs(meta["duration"] - audio_duration) > 1.5:
                raise PipelineError("audio_duration_mismatch", "Master audio duration differs significantly from metadata duration.")

        target_duration = float(meta["duration"])
        used_custom_engine = try_run_whitelisted_render_cmd(JOB_DIR, meta, RAW_VIDEO)
        if used_custom_engine:
            log_status("render_complete")
            normalize_audio_lufs(master_audio, NORMALIZED_AUDIO, target_duration)
            mux_video_and_audio(RAW_VIDEO, NORMALIZED_AUDIO, OUTPUT_VIDEO, target_duration)
            log_status("audio_mux_complete")
        else:
            render_comp_html_frames(JOB_DIR, meta, FRAMES_DIR, workers=workers)
            log_status("render_complete")
            normalize_audio_lufs(master_audio, NORMALIZED_AUDIO, target_duration)
            mux_frames_with_audio(FRAMES_DIR, NORMALIZED_AUDIO, OUTPUT_VIDEO, float(meta["fps"]))
            shutil.rmtree(FRAMES_DIR, ignore_errors=True)
            log_status("audio_mux_complete")

        qa_summary = run_qa_gate(
            OUTPUT_VIDEO,
            expected_width=TARGET_WIDTH,
            expected_height=TARGET_HEIGHT,
            expected_fps=float(meta["fps"]),
            expected_duration=target_duration,
        )
        log_status("qa_passed")

        motion_summary = run_motion_qa_gate(OUTPUT_VIDEO, qa_summary["duration_seconds"])
        log_status("motion_qa_passed")

        access_token = refresh_youtube_access_token()
        video_id = upload_to_youtube(OUTPUT_VIDEO, meta, access_token)
        log_status("upload_complete")

        receipt = {
            "video_id": video_id,
            "status": "uploaded",
            "uploaded_at": dt.datetime.now(dt.timezone.utc).isoformat(),
            "privacy_status": meta["privacyStatus"],
            **qa_summary,
            **motion_summary,
        }
        move_job_folder(drive, job_id, queue_folder_id, done_folder_id)
        upload_text_artifact(
            drive,
            job_id,
            "receipt.json",
            json.dumps(receipt, indent=2),
            "application/json",
        )
        log_status("job_moved_done")
        return 0

    except PipelineError as exc:
        log_status(f"error:{exc.code}")
        report = (
            f"status: failed\n"
            f"code: {exc.code}\n"
            f"timestamp: {dt.datetime.now(dt.timezone.utc).isoformat()}\n"
            f"detail: {sanitize_text(exc.detail)}\n"
        )
        try:
            move_job_folder(drive, job_id, queue_folder_id, failed_folder_id)
            upload_text_artifact(drive, job_id, "error.txt", report, "text/plain")
            log_status("job_moved_failed")
        except Exception:
            log_status("error:move_failed_folder_error")
        return 1

    except Exception as exc:
        log_status("error:unexpected_exception")
        report = (
            f"status: failed\n"
            f"code: unexpected_exception\n"
            f"type: {type(exc).__name__}\n"
            f"timestamp: {dt.datetime.now(dt.timezone.utc).isoformat()}\n"
            f"detail: {sanitize_text(str(exc))}\n"
        )
        try:
            move_job_folder(drive, job_id, queue_folder_id, failed_folder_id)
            upload_text_artifact(drive, job_id, "error.txt", report, "text/plain")
            log_status("job_moved_failed")
        except Exception:
            log_status("error:move_failed_folder_error")
        return 1

    finally:
        shutil.rmtree(WORK_DIR, ignore_errors=True)


if __name__ == "__main__":
    sys.exit(main())
