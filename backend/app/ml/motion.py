"""Cheap motion gate so YOLO and CLIP only run when something in the scene changes.

Fixed CCTV cameras look at an unchanging scene most of the time. A background
subtractor on a tiny grayscale copy of each sampled frame costs about a millisecond
and lets the pipeline skip detection on idle footage. It also has to ignore the
usual CCTV noise:

* burned-in clocks / OSD text that change every second,
* sensor noise and compression shimmer (especially at night),
* swaying trees, flickering lights: pixels that are "moving" most of the time,
* sudden global changes (IR switching, lights on/off, auto exposure) which are
  reported separately so the caller can refresh its scene view once.

A moving camera simply reports motion on (nearly) every frame, which degrades
gracefully to detecting every sampled frame.
"""

from __future__ import annotations

from dataclasses import dataclass

import cv2
import numpy as np

_WORK_WIDTH = 320


@dataclass
class MotionResult:
    active: bool          # meaningful motion somewhere in the frame
    fraction: float       # moving area as a fraction of the frame (after noise removal)
    global_change: bool   # most of the frame changed at once (lighting / camera cut)


class MotionGate:
    def __init__(
        self,
        min_area: float = 0.0015,
        global_fraction: float = 0.45,
        flicker_ratio: float = 0.4,
        warmup_frames: int = 30,
    ) -> None:
        self.min_area = min_area
        self.global_fraction = global_fraction
        self.flicker_ratio = flicker_ratio
        self.warmup_frames = warmup_frames
        self._subtractor = cv2.createBackgroundSubtractorMOG2(history=200, varThreshold=25, detectShadows=False)
        self._kernel = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (3, 3))
        self._hits: np.ndarray | None = None
        self._frames = 0
        self._shape: tuple[int, int] | None = None

    def _prepare(self, frame: np.ndarray) -> np.ndarray:
        h, w = frame.shape[:2]
        if self._shape is None:
            scale = _WORK_WIDTH / max(w, 1)
            self._shape = (max(int(w * scale), 16), max(int(h * scale), 16))
        gray = frame if frame.ndim == 2 else cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY)
        small = cv2.resize(gray, self._shape, interpolation=cv2.INTER_AREA)
        return cv2.GaussianBlur(small, (5, 5), 0)

    def update(self, frame: np.ndarray) -> MotionResult:
        small = self._prepare(frame)
        mask = self._subtractor.apply(small)
        self._frames += 1
        if self._frames == 1:
            # The subtractor has no background yet; treat the first frame as "new".
            self._hits = np.zeros(mask.shape, dtype=np.float32)
            return MotionResult(active=True, fraction=1.0, global_change=True)

        raw = mask > 0
        raw_fraction = float(raw.mean())
        assert self._hits is not None
        self._hits += raw
        if raw_fraction >= self.global_fraction:
            return MotionResult(active=True, fraction=raw_fraction, global_change=True)

        # Pixels that change most of the time (clock digits, leaves, flicker) are noise.
        if self._frames > self.warmup_frames:
            noisy = self._hits / self._frames > self.flicker_ratio
            mask = np.where(noisy, 0, mask).astype(np.uint8)
        mask = cv2.morphologyEx(mask, cv2.MORPH_OPEN, self._kernel)
        count, _, stats, _ = cv2.connectedComponentsWithStats(mask, connectivity=8)
        area = mask.shape[0] * mask.shape[1]
        largest = int(stats[1:, cv2.CC_STAT_AREA].max()) if count > 1 else 0
        moving = float(stats[1:, cv2.CC_STAT_AREA].sum()) / area if count > 1 else 0.0
        return MotionResult(active=largest / area >= self.min_area, fraction=moving, global_change=False)
