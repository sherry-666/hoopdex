"""Stage 1: Video upload validation, FFprobe metadata inspection, VFR detection, proxy generation, and frame extraction."""
from __future__ import annotations

import json
import math
import re
import subprocess
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import cv2
import numpy as np

from app.config import get_settings


SAFE_FILENAME_RE = re.compile(r"[^a-zA-Z0-9._-]+")


@dataclass
class VideoMetadata:
    width: int
    height: int
    fps: float
    is_vfr: bool
    duration_seconds: float
    frame_count: int
    codec: str
    pts_timebase: str
    raw_streams: list[dict[str, Any]]


def sanitize_filename(name: str) -> str:
    base = Path(name).name
    cleaned = SAFE_FILENAME_RE.sub("_", base).strip("._")
    return cleaned or "video.mp4"


def validate_video_extension(filename: str) -> str:
    settings = get_settings()
    ext = Path(filename).suffix.lower()
    if ext not in settings.allowed_video_extensions:
        raise ValueError(
            f"Unsupported video format '{ext}'. Allowed: {', '.join(settings.allowed_video_extensions)}"
        )
    return ext


def _parse_ratio(ratio_str: str | None) -> float:
    if not ratio_str or ratio_str in ("0/0", "N/A"):
        return 0.0
    if "/" in ratio_str:
        num, den = ratio_str.split("/", 1)
        try:
            d = float(den)
            return float(num) / d if d != 0 else 0.0
        except ValueError:
            return 0.0
    try:
        return float(ratio_str)
    except ValueError:
        return 0.0


def probe_video(video_path: Path) -> VideoMetadata:
    """Inspect video stream metadata using ffprobe (safe argv invocation, no shell)."""
    if not video_path.exists():
        raise FileNotFoundError(f"Video not found: {video_path}")

    cmd = [
        "ffprobe",
        "-v",
        "error",
        "-print_format",
        "json",
        "-show_format",
        "-show_streams",
        str(video_path),
    ]
    proc = subprocess.run(cmd, capture_output=True, text=True, check=False, timeout=60)
    if proc.returncode != 0:
        raise RuntimeError(f"ffprobe failed: {proc.stderr.strip() or 'invalid media file'}")

    data = json.loads(proc.stdout)
    streams = data.get("streams", [])
    vstream = next((s for s in streams if s.get("codec_type") == "video"), None)
    if not vstream:
        raise ValueError("Uploaded file contains no valid video stream.")

    width = int(vstream.get("width") or 0)
    height = int(vstream.get("height") or 0)
    if width <= 0 or height <= 0:
        raise ValueError("Video stream has invalid dimensions.")

    avg_fps = _parse_ratio(vstream.get("avg_frame_rate"))
    r_fps = _parse_ratio(vstream.get("r_frame_rate"))
    fps = avg_fps if avg_fps > 0 else (r_fps if r_fps > 0 else 30.0)
    is_vfr = bool(avg_fps > 0 and r_fps > 0 and abs(avg_fps - r_fps) / max(avg_fps, r_fps) > 0.05)

    fmt = data.get("format", {})
    duration = float(vstream.get("duration") or fmt.get("duration") or 0.0)
    nb_frames_raw = vstream.get("nb_frames")
    if nb_frames_raw and str(nb_frames_raw).isdigit():
        frame_count = int(nb_frames_raw)
    elif duration > 0 and fps > 0:
        frame_count = int(round(duration * fps))
    else:
        # Fallback count via OpenCV
        cap = cv2.VideoCapture(str(video_path))
        frame_count = int(cap.get(cv2.CAP_PROP_FRAME_COUNT) or 0)
        if duration <= 0 and fps > 0 and frame_count > 0:
            duration = frame_count / fps
        cap.release()

    codec = str(vstream.get("codec_name") or "unknown")
    pts_timebase = str(vstream.get("time_base") or "1/1000")

    return VideoMetadata(
        width=width,
        height=height,
        fps=round(fps, 3),
        is_vfr=is_vfr,
        duration_seconds=round(duration, 3),
        frame_count=frame_count,
        codec=codec,
        pts_timebase=pts_timebase,
        raw_streams=streams,
    )


def needs_browser_proxy(meta: VideoMetadata, video_path: Path) -> bool:
    """Return True if the video needs transcoding for reliable HTML5 browser seeking & VFR sync."""
    ext = video_path.suffix.lower()
    if ext not in (".mp4", ".webm"):
        return True
    if meta.codec.lower() not in ("h264", "avc1", "vp8", "vp9"):
        return True
    if meta.is_vfr:
        return True
    return False


def generate_browser_proxy(
    source_path: Path,
    proxy_path: Path,
    *,
    max_width: int = 1280,
    target_fps: float | None = None,
) -> Path:
    """Transcode a clean CFR H.264/AAC MP4 proxy with faststart atom for smooth HTML5 seeking."""
    proxy_path.parent.mkdir(parents=True, exist_ok=True)
    vf_parts = [f"scale='min({max_width},iw)':-2"]
    if target_fps and target_fps > 0:
        vf_parts.append(f"fps={target_fps:.3f}")
    vf = ",".join(vf_parts)

    cmd = [
        "ffmpeg",
        "-y",
        "-i",
        str(source_path),
        "-vf",
        vf,
        "-c:v",
        "libx264",
        "-preset",
        "veryfast",
        "-crf",
        "23",
        "-pix_fmt",
        "yuv420p",
        "-movflags",
        "+faststart",
        "-c:a",
        "aac",
        "-b:a",
        "128k",
        str(proxy_path),
    ]
    proc = subprocess.run(cmd, capture_output=True, text=True, check=False, timeout=600)
    if proc.returncode != 0:
        # Retry without audio stream if source has unusual/no audio codec
        cmd_no_audio = [
            "ffmpeg",
            "-y",
            "-i",
            str(source_path),
            "-vf",
            vf,
            "-c:v",
            "libx264",
            "-preset",
            "veryfast",
            "-crf",
            "23",
            "-pix_fmt",
            "yuv420p",
            "-movflags",
            "+faststart",
            "-an",
            str(proxy_path),
        ]
        proc2 = subprocess.run(cmd_no_audio, capture_output=True, text=True, check=False, timeout=600)
        if proc2.returncode != 0:
            raise RuntimeError(f"FFmpeg proxy generation failed: {proc2.stderr[-400:]}")
    return proxy_path


def extract_frame_at_timestamp(video_path: Path, timestamp: float) -> np.ndarray:
    """Extract a BGR image frame at the requested timestamp (seconds) using OpenCV."""
    cap = cv2.VideoCapture(str(video_path))
    if not cap.isOpened():
        raise RuntimeError(f"Cannot open video: {video_path}")
    try:
        fps = cap.get(cv2.CAP_PROP_FPS) or 30.0
        total_frames = int(cap.get(cv2.CAP_PROP_FRAME_COUNT) or 0)
        max_t = (total_frames - 1) / fps if total_frames > 1 and fps > 0 else max(0.0, timestamp)
        clamped_t = max(0.0, min(float(timestamp), max_t))
        cap.set(cv2.CAP_PROP_POS_MSEC, clamped_t * 1000.0)
        ok, frame = cap.read()
        if not ok or frame is None:
            # Fallback to frame index seek
            idx = max(0, min(total_frames - 1 if total_frames > 0 else 0, int(round(clamped_t * fps))))
            cap.set(cv2.CAP_PROP_POS_FRAMES, idx)
            ok, frame = cap.read()
        if not ok or frame is None:
            raise RuntimeError(f"Unable to read frame at t={timestamp:.3f}s")
        return frame
    finally:
        cap.release()


def generate_thumbnail(video_path: Path, thumb_path: Path, timestamp: float = 0.5) -> Path:
    thumb_path.parent.mkdir(parents=True, exist_ok=True)
    frame = extract_frame_at_timestamp(video_path, timestamp)
    h, w = frame.shape[:2]
    target_w = 480
    if w > target_w:
        scale = target_w / float(w)
        frame = cv2.resize(frame, (target_w, int(round(h * scale))), interpolation=cv2.INTER_AREA)
    cv2.imwrite(str(thumb_path), frame, [int(cv2.IMWRITE_JPEG_QUALITY), 85])
    return thumb_path


def sample_video_frames(
    video_path: Path,
    start_time: float,
    end_time: float,
    sample_fps: float,
    max_width: int = 960,
) -> list[tuple[float, int, np.ndarray, float]]:
    """Sample frames sequentially with accurate presentation timestamps (PTS).

    Returns list of (timestamp_sec, original_frame_idx, resized_bgr_frame, scale_factor_to_orig).
    `scale_factor_to_orig` converts resized pixels back to original video pixel coordinates.
    """
    cap = cv2.VideoCapture(str(video_path))
    if not cap.isOpened():
        raise RuntimeError(f"Cannot open video: {video_path}")

    results: list[tuple[float, int, np.ndarray, float]] = []
    try:
        native_fps = cap.get(cv2.CAP_PROP_FPS) or 30.0
        total_frames = int(cap.get(cv2.CAP_PROP_FRAME_COUNT) or 0)
        step_sec = 1.0 / max(0.5, sample_fps)

        if start_time > 0:
            cap.set(cv2.CAP_PROP_POS_MSEC, start_time * 1000.0)

        next_target = start_time
        frame_idx = int(cap.get(cv2.CAP_PROP_POS_FRAMES) or 0)
        while True:
            ok, frame = cap.read()
            if not ok or frame is None:
                break
            pos_msec = cap.get(cv2.CAP_PROP_POS_MSEC)
            # Some containers return 0 for POS_MSEC on the last/first frames; reconcile with frame index
            ts = pos_msec / 1000.0 if pos_msec > 0 else (frame_idx / native_fps)
            if ts < start_time - 0.0005:
                frame_idx += 1
                continue
            # Clip boundaries are in milliseconds. A splice belongs only to the next clip.
            if ts >= end_time - 0.0005:
                break
            if ts + 0.0005 >= next_target:
                h, w = frame.shape[:2]
                scale_to_orig = 1.0
                if w > max_width:
                    scale = max_width / float(w)
                    resized = cv2.resize(
                        frame,
                        (max_width, max(2, int(round(h * scale)))),
                        interpolation=cv2.INTER_AREA,
                    )
                    scale_to_orig = float(w) / float(resized.shape[1])
                else:
                    resized = frame
                results.append((round(ts, 4), frame_idx, resized, scale_to_orig))
                next_target = ts + step_sec
            frame_idx += 1
            if total_frames > 0 and frame_idx >= total_frames + 5:
                break
    finally:
        cap.release()
    return results
