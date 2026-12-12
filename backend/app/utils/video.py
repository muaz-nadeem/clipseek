"""Video probing, fast sampled decoding, and small frame helpers."""

from __future__ import annotations

import logging
import math
import re
import shutil
import subprocess
from dataclasses import dataclass
from functools import lru_cache
from typing import Iterator

import cv2
import numpy as np

logger = logging.getLogger(__name__)

# Codecs/containers that browsers can play directly from the original file.
BROWSER_CODECS = {"h264", "vp8", "vp9", "av1"}
BROWSER_CONTAINERS = {".mp4", ".m4v", ".mov", ".webm"}


@lru_cache(maxsize=1)
def ffmpeg_executable() -> str:
    installed = shutil.which("ffmpeg")
    if installed:
        return installed
    try:
        from imageio_ffmpeg import get_ffmpeg_exe
    except ImportError as exc:  # pragma: no cover - depends on the environment
        raise RuntimeError("FFmpeg is not installed. Install it or `pip install imageio-ffmpeg`.") from exc
    return get_ffmpeg_exe()


@dataclass
class VideoInfo:
    duration: float | None
    fps: float | None
    width: int
    height: int
    codec: str | None
    has_video: bool

    def browser_playable(self, suffix: str) -> bool:
        return bool(self.codec in BROWSER_CODECS and suffix.lower() in BROWSER_CONTAINERS)


_DURATION_RE = re.compile(r"Duration:\s*(\d+):(\d+):(\d+(?:\.\d+)?)")
_VIDEO_RE = re.compile(r"Stream #\S+.*?Video:\s*([a-zA-Z0-9_]+)[^\n]*?(\d{2,5})x(\d{2,5})")
_FPS_RE = re.compile(r"(\d+(?:\.\d+)?)\s*fps")


def _ffmpeg_probe(path: str) -> tuple[float | None, str | None, int, int, float | None]:
    """Parse `ffmpeg -i` output; ffprobe is not bundled with imageio-ffmpeg."""
    try:
        proc = subprocess.run(
            [ffmpeg_executable(), "-hide_banner", "-nostdin", "-i", path],
            stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, timeout=60,
        )
    except (OSError, RuntimeError, subprocess.TimeoutExpired):
        return None, None, 0, 0, None
    text = proc.stderr.decode("utf-8", "replace")
    duration = None
    if match := _DURATION_RE.search(text):
        h, m, s = match.groups()
        duration = int(h) * 3600 + int(m) * 60 + float(s)
    codec, width, height, fps = None, 0, 0, None
    if match := _VIDEO_RE.search(text):
        codec = match.group(1).lower()
        width, height = int(match.group(2)), int(match.group(3))
        line = text[match.start(): text.find("\n", match.start())]
        if fps_match := _FPS_RE.search(line):
            fps = float(fps_match.group(1))
    return duration, codec, width, height, fps


def probe_video(path: str) -> VideoInfo:
    """Best-effort metadata. Container durations from CCTV exporters are often wrong,
    so this combines FFmpeg's header with OpenCV's frame count."""
    duration, codec, width, height, fps = _ffmpeg_probe(path)
    cap = cv2.VideoCapture(path)
    cv_ok = cap.isOpened()
    cv_frames = cv_fps = 0.0
    if cv_ok:
        cv_fps = cap.get(cv2.CAP_PROP_FPS) or 0.0
        cv_frames = cap.get(cv2.CAP_PROP_FRAME_COUNT) or 0.0
        width = width or int(cap.get(cv2.CAP_PROP_FRAME_WIDTH) or 0)
        height = height or int(cap.get(cv2.CAP_PROP_FRAME_HEIGHT) or 0)
        ok, _ = cap.read()
        cv_ok = bool(ok)
    cap.release()
    # Some DVR exports report absurd frame rates (1000 fps); ignore those.
    if fps is None or not (0 < fps <= 240):
        fps = cv_fps if 0 < cv_fps <= 240 else None
    if (duration is None or duration <= 0) and fps and cv_frames > 0:
        duration = cv_frames / fps
    has_video = bool(codec) or cv_ok
    return VideoInfo(duration=duration if duration and duration > 0 else None, fps=fps,
                     width=width, height=height, codec=codec, has_video=has_video)


def probe_duration(video_path: str) -> float | None:
    return probe_video(video_path).duration


def _scaled_size(width: int, height: int, max_width: int) -> tuple[int, int]:
    if width <= 0 or height <= 0:
        return 0, 0
    if width > max_width:
        height = int(round(height * max_width / width))
        width = max_width
    # Even dimensions keep the scaler happy with subsampled formats.
    return max(width - width % 2, 2), max(height - height % 2, 2)


def iter_sampled_frames(
    path: str, sample_fps: float, max_width: int, info: VideoInfo | None = None,
) -> Iterator[tuple[float, np.ndarray]]:
    """Yield (timestamp_sec, BGR frame) at a fixed sampling rate.

    FFmpeg decodes, drops, and downsizes frames in its own (multi-threaded) process, so
    Python only sees the frames it analyses. Timestamps come from the output frame
    index, which the fps filter derives from real presentation times: this stays
    correct for variable-frame-rate CCTV exports with bogus header frame rates.
    Falls back to OpenCV if FFmpeg cannot read the file.
    """
    info = info or probe_video(path)
    width, height = _scaled_size(info.width, info.height, max_width)
    if width and height:
        try:
            yield from _iter_ffmpeg(path, sample_fps, width, height)
            return
        except _FfmpegUnavailable as exc:
            logger.warning("FFmpeg decode unavailable (%s); falling back to OpenCV", exc)
    yield from _iter_opencv(path, sample_fps, max_width, info)


class _FfmpegUnavailable(Exception):
    pass


def _iter_ffmpeg(path: str, sample_fps: float, width: int, height: int) -> Iterator[tuple[float, np.ndarray]]:
    command = [
        ffmpeg_executable(), "-hide_banner", "-loglevel", "error", "-nostdin",
        "-i", path, "-an", "-sn", "-dn",
        "-vf", f"fps={sample_fps:g}:round=near,scale={width}:{height}:flags=fast_bilinear",
        "-pix_fmt", "bgr24", "-f", "rawvideo", "-",
    ]
    try:
        proc = subprocess.Popen(command, stdout=subprocess.PIPE, stderr=subprocess.PIPE, bufsize=10 ** 7)
    except (OSError, RuntimeError) as exc:
        raise _FfmpegUnavailable(str(exc)) from exc
    frame_bytes = width * height * 3
    index = 0
    try:
        assert proc.stdout is not None
        while True:
            buffer = proc.stdout.read(frame_bytes)
            if len(buffer) < frame_bytes:
                break
            frame = np.frombuffer(buffer, dtype=np.uint8).reshape(height, width, 3)
            yield index / sample_fps, frame
            index += 1
    finally:
        if proc.poll() is None:
            proc.kill()
        _, stderr = proc.communicate()
    if index == 0:
        message = stderr.decode("utf-8", "replace").strip().splitlines()
        raise _FfmpegUnavailable(message[-1] if message else "no frames decoded")


def _iter_opencv(path: str, sample_fps: float, max_width: int, info: VideoInfo) -> Iterator[tuple[float, np.ndarray]]:
    cap = cv2.VideoCapture(path)
    if not cap.isOpened():
        raise RuntimeError("This file could not be decoded as video.")
    fps = info.fps or cap.get(cv2.CAP_PROP_FPS) or 25.0
    step = max(1, int(round(fps / sample_fps)))
    index = 0
    try:
        while cap.grab():
            if index % step == 0:
                ok, frame = cap.retrieve()
                if not ok:
                    break
                h, w = frame.shape[:2]
                if w > max_width:
                    frame = cv2.resize(frame, _scaled_size(w, h, max_width), interpolation=cv2.INTER_AREA)
                pos = cap.get(cv2.CAP_PROP_POS_MSEC)
                yield (pos / 1000.0 if pos and pos > 0 else index / fps), frame
            index += 1
    finally:
        cap.release()


def grab_frame_jpeg(path: str, timestamp: float, width: int = 480) -> bytes:
    """Return one frame as JPEG using fast input seeking."""
    command = [
        ffmpeg_executable(), "-hide_banner", "-loglevel", "error", "-nostdin",
        "-ss", f"{max(timestamp, 0):.3f}", "-i", path, "-frames:v", "1", "-an",
        "-vf", f"scale={width}:-2", "-q:v", "5", "-f", "image2pipe", "-vcodec", "mjpeg", "-",
    ]
    proc = subprocess.run(command, stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=30)
    if proc.returncode != 0 or not proc.stdout:
        raise RuntimeError("Could not read a frame at that time")
    return proc.stdout


def crop_bgr(frame: np.ndarray, x1: float, y1: float, x2: float, y2: float, pad: float = 0.0) -> np.ndarray | None:
    """Crop a box, optionally expanded by `pad` (fraction of box size) for context."""
    h, w = frame.shape[:2]
    if pad:
        dx, dy = (x2 - x1) * pad, (y2 - y1) * pad
        x1, y1, x2, y2 = x1 - dx, y1 - dy, x2 + dx, y2 + dy
    left = max(int(np.floor(x1)), 0)
    top = max(int(np.floor(y1)), 0)
    right = min(int(np.ceil(x2)), w)
    bottom = min(int(np.ceil(y2)), h)
    if right <= left or bottom <= top:
        return None
    return frame[top:bottom, left:right]


def is_mostly_grayscale(frame: np.ndarray) -> bool:
    """Night/IR CCTV footage is monochrome; colour queries cannot work on it."""
    small = cv2.resize(frame, (64, 36), interpolation=cv2.INTER_AREA)
    saturation = cv2.cvtColor(small, cv2.COLOR_BGR2HSV)[..., 1]
    return float(np.mean(saturation)) < 12.0


def format_timestamp(seconds: float) -> str:
    if not math.isfinite(seconds):
        seconds = 0.0
    total = max(int(seconds), 0)
    h = total // 3600
    m = (total % 3600) // 60
    s = total % 60
    if h > 0:
        return f"{h:02d}:{m:02d}:{s:02d}"
    return f"{m:02d}:{s:02d}"
