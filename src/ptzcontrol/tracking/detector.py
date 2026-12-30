"""Person detector: YOLOX (Apache-2.0) ONNX models, CPU friendly.

Models (download with ``python tools/download_models.py``):
    yolox_tiny.onnx  20 MB  416x416  better for small/distant people (default)
    yolox_nano.onnx  3.6 MB 416x416  fastest

Runs on onnxruntime when installed (faster, can use DirectML GPU later), otherwise on
OpenCV's DNN module, so the only hard dependency is opencv.
"""
from __future__ import annotations

import logging
import os
from dataclasses import dataclass
from pathlib import Path
from typing import Optional

import cv2
import numpy as np

from ..paths import find_model

log = logging.getLogger(__name__)

MODELS = {
    "yolox_tiny": ("yolox_tiny.onnx", 416),
    "yolox_nano": ("yolox_nano.onnx", 416),
}
PERSON = 0


@dataclass
class Detection:
    box: tuple          # normalised (x1, y1, x2, y2) in [0, 1]
    score: float


def letterbox(img: np.ndarray, size: int) -> tuple[np.ndarray, float]:
    h, w = img.shape[:2]
    r = min(size / h, size / w)
    nh, nw = int(round(h * r)), int(round(w * r))
    canvas = np.full((size, size, 3), 114, dtype=np.uint8)
    canvas[:nh, :nw] = cv2.resize(img, (nw, nh), interpolation=cv2.INTER_LINEAR)
    return canvas, r


def yolox_decode(out: np.ndarray, size: int) -> np.ndarray:
    """Raw YOLOX head output (N, 85) -> (N, 85) with absolute cx, cy, w, h in input pixels."""
    grids, strides = [], []
    for stride in (8, 16, 32):
        hs = ws = size // stride
        xv, yv = np.meshgrid(np.arange(ws), np.arange(hs))
        grids.append(np.stack((xv, yv), 2).reshape(-1, 2))
        strides.append(np.full((hs * ws, 1), stride))
    grid = np.concatenate(grids, 0).astype(np.float32)
    stride = np.concatenate(strides, 0).astype(np.float32)
    out = out.copy()
    out[:, :2] = (out[:, :2] + grid) * stride
    out[:, 2:4] = np.exp(out[:, 2:4]) * stride
    return out


class PersonDetector:
    def __init__(self, model: str = "yolox_tiny", confidence: float = 0.4, nms: float = 0.45,
                 model_path: Optional[Path] = None, threads: Optional[int] = None):
        fname, self.size = MODELS.get(model, MODELS["yolox_tiny"])
        path = model_path or find_model(fname)
        if path is None:
            # fall back to whichever model is present
            for alt, (alt_file, alt_size) in MODELS.items():
                p = find_model(alt_file)
                if p is not None:
                    log.warning("Model %s not found, using %s", fname, alt_file)
                    path, self.size = p, alt_size
                    break
        if path is None:
            raise FileNotFoundError(
                "No person-detection model found. Run setup.bat (or python tools/download_models.py).")
        self.path = Path(path)
        self.confidence = confidence
        self.nms = nms
        self._ort = None
        self._net = None
        threads = threads or max(1, (os.cpu_count() or 4) // 3)
        try:
            import onnxruntime as ort
            so = ort.SessionOptions()
            so.intra_op_num_threads = threads      # leave CPU for OBS / the encoder
            so.inter_op_num_threads = 1
            so.graph_optimization_level = ort.GraphOptimizationLevel.ORT_ENABLE_ALL
            self._ort = ort.InferenceSession(str(self.path), so, providers=["CPUExecutionProvider"])
            self._input = self._ort.get_inputs()[0].name
            self.backend = "onnxruntime"
        except Exception as e:  # noqa: BLE001
            log.info("onnxruntime unavailable (%s) - using OpenCV DNN", e)
            self._net = cv2.dnn.readNetFromONNX(str(self.path))
            cv2.setNumThreads(threads)
            self.backend = "opencv-dnn"
        log.info("Person detector: %s via %s", self.path.name, self.backend)

    def detect(self, frame: np.ndarray) -> list[Detection]:
        h, w = frame.shape[:2]
        img, r = letterbox(frame, self.size)
        blob = img.transpose(2, 0, 1)[None].astype(np.float32)   # YOLOX: BGR 0..255, no normalisation
        if self._ort is not None:
            out = self._ort.run(None, {self._input: blob})[0][0]
        else:
            self._net.setInput(blob)
            out = self._net.forward()[0]
        out = yolox_decode(out, self.size)
        scores = out[:, 4] * out[:, 5 + PERSON]
        keep = scores >= self.confidence
        if not np.any(keep):
            return []
        boxes, scores = out[keep, :4], scores[keep]
        x1 = (boxes[:, 0] - boxes[:, 2] / 2) / r
        y1 = (boxes[:, 1] - boxes[:, 3] / 2) / r
        bw, bh = boxes[:, 2] / r, boxes[:, 3] / r
        idx = cv2.dnn.NMSBoxes(np.stack([x1, y1, bw, bh], 1).tolist(), scores.tolist(), self.confidence, self.nms)
        dets = []
        for i in np.array(idx).reshape(-1):
            bx1, by1 = max(0.0, x1[i] / w), max(0.0, y1[i] / h)
            bx2, by2 = min(1.0, (x1[i] + bw[i]) / w), min(1.0, (y1[i] + bh[i]) / h)
            if bx2 > bx1 and by2 > by1:
                dets.append(Detection((float(bx1), float(by1), float(bx2), float(by2)), float(scores[i])))
        return dets
