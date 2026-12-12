"""Background video indexing pipeline.

decode (FFmpeg, sampled + downscaled) -> motion gate -> YOLO -> ByteTrack
    -> appearance gate -> CLIP (batched) -> embedding gate -> PostgreSQL

Designed for fixed CCTV cameras, where most frames show an unchanged scene:
YOLO and CLIP only run when something moves (plus a periodic keyframe so parked
or stationary objects are still indexed). Footage from moving cameras simply
reports motion on every frame and is processed like any other video.
"""

from __future__ import annotations

import logging
import subprocess
import threading
import time
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path

import cv2
import numpy as np
from PIL import Image

from app.config import (
    CHANGE_THRESHOLD,
    CLIP_BATCH_SIZE,
    EMBED_HEARTBEAT_SEC,
    EMBED_MIN_GAP_SEC,
    INDEX_MAX_WIDTH,
    INDEX_TARGET_FPS,
    KEYFRAME_INTERVAL_SEC,
    MAX_GAP_SEC,
    MIN_CROP_PX,
    MOTION_GATING,
    MOTION_HANGOVER_SEC,
    MOTION_MIN_AREA,
    SCENE_INTERVAL_SEC,
)
from app.database import models
from app.database.connection import db_session
from app.ml.detector import ObjectDetector
from app.ml.embedding_gate import TrackEmbeddingGate
from app.ml.frame_gate import HashAppearanceGate
from app.ml.motion import MotionGate
from app.ml.tracker import ObjectTracker
from app.services.clip_service import clip_service
from app.services.storage import get_storage, playback_path
from app.utils.index_policy import SCENE_CLASS, SCENE_TRACK_ID
from app.utils.video import (
    crop_bgr,
    ffmpeg_executable,
    is_mostly_grayscale,
    iter_sampled_frames,
    probe_video,
)

logger = logging.getLogger(__name__)

_detector: ObjectDetector | None = None
_detector_lock = threading.Lock()
# Search keeps per-video embedding matrices in memory; indexing invalidates them.
index_listeners: list = []


def _get_detector() -> ObjectDetector:
    global _detector
    if _detector is None:
        with _detector_lock:
            if _detector is None:
                _detector = ObjectDetector()
    return _detector


def warm_models() -> None:
    """Load YOLO and CLIP ahead of the first upload."""
    started = time.perf_counter()
    try:
        _get_detector().detect(np.zeros((64, 64, 3), dtype=np.uint8))
        clip_service.embed_text("warmup")
    except Exception:
        logger.exception("Model warmup failed; models will load on first index")
        return
    logger.info("Models warm in %.1fs", time.perf_counter() - started)


class IndexingCancelled(Exception):
    """The video was deleted (or re-queued) while it was being indexed."""


def _square(image_bgr: np.ndarray, size: int = 224) -> Image.Image:
    """Letterbox to a square so CLIP's center crop keeps the whole object/scene.

    CLIP resizes the short side and center-crops; a tall person crop would lose head
    and feet, and a 16:9 CCTV frame would lose both sides of the scene.
    """
    h, w = image_bgr.shape[:2]
    scale = size / max(h, w)
    resized = cv2.resize(image_bgr, (max(int(w * scale), 1), max(int(h * scale), 1)),
                         interpolation=cv2.INTER_AREA if scale < 1 else cv2.INTER_LINEAR)
    canvas = np.full((size, size, 3), 114, dtype=np.uint8)
    rh, rw = resized.shape[:2]
    top, left = (size - rh) // 2, (size - rw) // 2
    canvas[top:top + rh, left:left + rw] = resized
    return Image.fromarray(cv2.cvtColor(canvas, cv2.COLOR_BGR2RGB))


@dataclass
class _Span:
    start: float
    end: float
    max_conf: float
    classes: Counter = field(default_factory=Counter)


@dataclass
class IndexStats:
    sampled: int = 0
    detected: int = 0
    embedded: int = 0
    stored: int = 0
    decode_seconds: float = 0.0
    detect_seconds: float = 0.0
    embed_seconds: float = 0.0
    grayscale_votes: list[bool] = field(default_factory=list)
    last_timestamp: float = 0.0


class IndexingService:
    def index_video(self, video_id: int) -> None:
        with db_session() as conn:
            video = models.get_video(conn, video_id)
            if video is None:
                logger.error("index_video: video %s not found", video_id)
                return
            models.update_video_status(conn, video_id, "processing", error_message=None)
            models.update_video_progress(conn, video_id, 0.0, object_count=0)
            stored_path = video.stored_path

        started = time.perf_counter()
        try:
            local_path = get_storage().local_path(stored_path, "videos")
            if not local_path.exists():
                raise RuntimeError("The uploaded file is missing from storage.")
            info = probe_video(str(local_path))
            if not info.has_video:
                raise RuntimeError("This file does not contain a readable video stream.")
            stats = self._run_pipeline(video_id, str(local_path), info.duration, info)
            duration = max(info.duration or 0.0, stats.last_timestamp) or None
            grayscale = bool(stats.grayscale_votes) and (
                sum(stats.grayscale_votes) / len(stats.grayscale_votes) >= 0.5
            )
            playable = info.browser_playable(local_path.suffix)
            with db_session() as conn:
                models.set_video_metadata(
                    conn, video_id, duration=duration, width=info.width or None,
                    height=info.height or None, playable=playable, grayscale=grayscale,
                    index_seconds=time.perf_counter() - started,
                )
                models.update_video_status(conn, video_id, "completed", duration=duration,
                                           error_message=None, mark_indexed=True)
                models.update_video_progress(conn, video_id, 1.0, object_count=stats.stored)
            self._notify(video_id)
            logger.info("Indexed video %s in %.1fs (%s vectors)", video_id,
                        time.perf_counter() - started, stats.stored)
            if not playable:
                self._make_playback_copy(video_id, local_path, info.codec)
        except IndexingCancelled:
            logger.info("Indexing of video %s cancelled", video_id)
        except Exception as exc:
            with db_session() as conn:
                if models.get_video_status(conn, video_id) is None:
                    # Deleted mid-batch (e.g. a foreign-key error on insert): a cancellation.
                    logger.info("Indexing of video %s stopped: the video was deleted", video_id)
                    return
                logger.exception("Indexing failed for video %s", video_id)
                models.delete_objects_for_video(conn, video_id)
                models.update_video_status(conn, video_id, "failed", error_message=_friendly(exc))
            raise

    @staticmethod
    def _notify(video_id: int) -> None:
        for listener in index_listeners:
            try:
                listener(video_id)
            except Exception:  # pragma: no cover - listeners are best effort
                logger.exception("Index listener failed")

    def _make_playback_copy(self, video_id: int, source: Path, codec: str | None) -> None:
        """Browsers cannot play AVI/MKV/HEVC/raw DVR streams. Build an H.264 MP4 once."""
        target = playback_path(source)
        temporary = target.with_name(target.stem + ".part.mp4")
        if codec == "h264":
            video_args = ["-c:v", "copy"]  # Remux only: near-instant.
        else:
            video_args = ["-c:v", "libx264", "-preset", "veryfast", "-crf", "26",
                          "-vf", "scale='min(1280,iw)':-2", "-pix_fmt", "yuv420p"]
        command = [ffmpeg_executable(), "-hide_banner", "-loglevel", "error", "-nostdin", "-y",
                   "-i", str(source), "-map", "0:v:0", *video_args, "-an",
                   "-movflags", "+faststart", str(temporary)]
        try:
            subprocess.run(command, check=True, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, timeout=4 * 3600)
            if codec == "h264" and temporary.stat().st_size == 0:
                raise RuntimeError("empty remux")
            temporary.replace(target)
            with db_session() as conn:
                if models.get_video_status(conn, video_id) is not None:
                    models.set_video_metadata(conn, video_id, playable=True)
            logger.info("Built browser playback copy for video %s", video_id)
        except Exception:
            logger.exception("Could not build a playback copy for video %s; clips will be transcoded on demand", video_id)
        finally:
            temporary.unlink(missing_ok=True)

    def _run_pipeline(self, video_id: int, video_path: str, duration: float | None, info=None) -> IndexStats:
        stats = IndexStats()
        detector = _get_detector()
        tracker = ObjectTracker(frame_rate=INDEX_TARGET_FPS)
        motion = MotionGate(min_area=MOTION_MIN_AREA)
        crop_gate = HashAppearanceGate(max_gap_sec=EMBED_HEARTBEAT_SEC)
        scene_gate = HashAppearanceGate(max_distance=10, max_gap_sec=MAX_GAP_SEC)
        vector_gate = TrackEmbeddingGate(threshold=CHANGE_THRESHOLD, max_gap_sec=MAX_GAP_SEC)
        spans: dict[int, _Span] = {}
        last_embedded: dict[int, float] = {}
        pending: list[tuple[Image.Image, dict]] = []
        last_motion = last_detect = last_scene = float("-inf")
        last_progress = last_cancel_check = time.monotonic()
        next_gray_check = 0.0

        with db_session() as conn:
            models.delete_objects_for_video(conn, video_id)
            conn.commit()

            def flush() -> None:
                if not pending:
                    return
                before = time.perf_counter()
                vectors = clip_service.embed_images([image for image, _ in pending])
                stats.embed_seconds += time.perf_counter() - before
                stats.embedded += len(pending)
                rows = []
                for (_, row), vector in zip(pending, vectors, strict=True):
                    if vector_gate.accept(row["track_id"], vector, row["timestamp"]).store:
                        rows.append({**row, "embedding": vector})
                models.insert_objects(conn, video_id, rows)
                conn.commit()
                stats.stored += len(rows)
                pending.clear()

            def queue(image: Image.Image, row: dict) -> None:
                pending.append((image, row))
                if len(pending) >= CLIP_BATCH_SIZE:
                    flush()

            decode_started = time.perf_counter()
            for index, (timestamp, frame) in enumerate(
                iter_sampled_frames(video_path, INDEX_TARGET_FPS, INDEX_MAX_WIDTH, info)
            ):
                stats.decode_seconds += time.perf_counter() - decode_started
                stats.sampled += 1
                stats.last_timestamp = timestamp
                height, width = frame.shape[:2]

                if timestamp >= next_gray_check:
                    stats.grayscale_votes.append(is_mostly_grayscale(frame))
                    next_gray_check = timestamp + 30.0

                state = motion.update(frame) if MOTION_GATING else None
                if state is None or state.active:
                    last_motion = timestamp
                run_detection = (
                    state is None
                    or state.active
                    or timestamp - last_motion <= MOTION_HANGOVER_SEC
                    or timestamp - last_detect >= KEYFRAME_INTERVAL_SEC
                )

                if run_detection:
                    last_detect = timestamp
                    before = time.perf_counter()
                    result = detector.detect(frame)
                    tracks = tracker.update(result.boxes, frame)
                    stats.detect_seconds += time.perf_counter() - before
                    stats.detected += 1
                    for track in tracks:
                        x1, y1, x2, y2, track_id, score, cls_id, _ = track.tolist()
                        track_id = int(track_id)
                        class_name = result.names[int(cls_id)]
                        span = spans.get(track_id)
                        if span is None:
                            span = spans[track_id] = _Span(timestamp, timestamp, float(score))
                        span.end = timestamp
                        span.max_conf = max(span.max_conf, float(score))
                        span.classes[class_name] += 1

                        if min(x2 - x1, y2 - y1) < MIN_CROP_PX:
                            continue
                        if timestamp - last_embedded.get(track_id, float("-inf")) < EMBED_MIN_GAP_SEC:
                            continue
                        crop = crop_bgr(frame, x1, y1, x2, y2, pad=0.12)
                        if crop is None or not crop_gate.accept(track_id, crop, timestamp).store:
                            continue
                        last_embedded[track_id] = timestamp
                        queue(_square(crop), dict(
                            track_id=track_id, class_name=class_name, confidence=float(score),
                            timestamp=timestamp, frame_number=index,
                            bounding_box=[max(x1 / width, 0.0), max(y1 / height, 0.0),
                                          min(x2 / width, 1.0), min(y2 / height, 1.0)],
                        ))

                # Whole-frame vectors catch what crops miss: weather, lighting, crowds,
                # objects YOLO has no class for. Unchanged scenes are skipped cheaply.
                if SCENE_INTERVAL_SEC > 0 and (
                    timestamp - last_scene >= SCENE_INTERVAL_SEC or (state is not None and state.global_change)
                ):
                    last_scene = timestamp
                    if scene_gate.accept(SCENE_TRACK_ID, frame, timestamp).store:
                        queue(_square(frame), dict(
                            track_id=SCENE_TRACK_ID, class_name=SCENE_CLASS, confidence=1.0,
                            timestamp=timestamp, frame_number=index, bounding_box=[0.0, 0.0, 1.0, 1.0],
                        ))

                now = time.monotonic()
                if now - last_cancel_check >= 3.0:
                    last_cancel_check = now
                    if models.get_video_status(conn, video_id) != "processing":
                        raise IndexingCancelled()
                if now - last_progress >= 1.0:
                    last_progress = now
                    progress = min(timestamp / duration, 0.99) if duration else 0.0
                    models.update_video_progress(conn, video_id, progress, object_count=stats.stored)
                    conn.commit()
                decode_started = time.perf_counter()

            if stats.sampled == 0:
                raise RuntimeError("No frames could be decoded from this video.")
            flush()
            end_pad = 1.0 / INDEX_TARGET_FPS
            models.insert_tracks(conn, video_id, [
                dict(track_id=track_id, class_name=span.classes.most_common(1)[0][0],
                     start_time=span.start, end_time=span.end + end_pad, max_confidence=span.max_conf)
                for track_id, span in spans.items()
            ])
            conn.commit()

        logger.info(
            "Index metrics video=%s sampled=%s detected=%s embedded=%s stored=%s tracks=%s "
            "decode=%.1fs detect=%.1fs clip=%.1fs",
            video_id, stats.sampled, stats.detected, stats.embedded, stats.stored, len(spans),
            stats.decode_seconds, stats.detect_seconds, stats.embed_seconds,
        )
        return stats


def _friendly(exc: Exception) -> str:
    text = str(exc) or exc.__class__.__name__
    if "moov atom not found" in text or "Invalid data found" in text:
        return "The file is damaged or incomplete (was the recording finished/exported fully?)."
    return text[:500]


indexing_service = IndexingService()
