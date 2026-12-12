"""YOLO object detection wrapper (PyTorch on GPU, OpenVINO on CPU when available)."""

from __future__ import annotations

import importlib.util
import logging
from pathlib import Path
from typing import Any

import numpy as np
import torch
from ultralytics import YOLO

from app.config import YOLO_BACKEND, YOLO_CONF, YOLO_IMGSZ, YOLO_MODEL
from app.ml.runtime import configure_cpu_threads

logger = logging.getLogger(__name__)


def _openvino_model(weights: str, imgsz: int) -> str | None:
    """Export once next to the weights and reuse; returns None when unavailable."""
    if importlib.util.find_spec("openvino") is None:
        return None
    source = Path(weights)
    target = source.with_name(f"{source.stem}_{imgsz}_openvino_model")
    if (target / f"{source.stem}.xml").exists() or any(target.glob("*.xml")):
        return str(target)
    try:
        logger.info("Exporting %s to OpenVINO (one-time)", source.name)
        exported = Path(YOLO(str(source)).export(format="openvino", imgsz=imgsz, half=False, dynamic=False, verbose=False))
        if exported != target:
            if target.exists():
                import shutil

                shutil.rmtree(target)
            exported.rename(target)
        return str(target)
    except Exception:
        logger.exception("OpenVINO export failed; using PyTorch")
        return None


class ObjectDetector:
    def __init__(self, model_path: str | None = None) -> None:
        weights = model_path or YOLO_MODEL
        cuda = torch.cuda.is_available()
        self.device: int | str = 0 if cuda else "cpu"
        self.half = cuda
        self.backend = "torch"
        if not cuda:
            configure_cpu_threads()
            if YOLO_BACKEND in {"auto", "openvino"} and weights.endswith(".pt"):
                exported = _openvino_model(weights, YOLO_IMGSZ)
                if exported:
                    weights, self.backend = exported, "openvino"
                elif YOLO_BACKEND == "openvino":
                    raise RuntimeError("IVS_YOLO_BACKEND=openvino but the export is unavailable")
        self.model = YOLO(weights, task="detect")
        logger.info("YOLO running on %s (%s)", "cuda:0" if cuda else "cpu", self.backend)

    def detect(self, frame: np.ndarray, conf: float | None = None) -> Any:
        """Return Ultralytics Results[0] for a single BGR frame."""
        result = self.model(
            frame, conf=YOLO_CONF if conf is None else conf, imgsz=YOLO_IMGSZ,
            verbose=False, device=self.device, half=self.half,
        )[0]
        if not self.half:
            # First prediction initializes the backend and resets torch threads.
            configure_cpu_threads()
        return result
