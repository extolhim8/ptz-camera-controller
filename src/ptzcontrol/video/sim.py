"""Renders what the simulated PTZ camera (camera/mock.py) sees, for demo mode and tests."""
from __future__ import annotations

from typing import Optional

import cv2
import numpy as np

from ..camera.mock import SIM, SimWorld
from ..tracking.detector import Detection
from .sources import FrameSource


class SimSource(FrameSource):
    name = "mock"

    def __init__(self, width: int = 640, world: Optional[SimWorld] = None):
        self.width = width
        self.height = int(width * 9 / 16)
        self.world = world or SIM

    def read(self) -> Optional[np.ndarray]:
        w, h = self.width, self.height
        world = self.world
        world.step()
        img = np.zeros((h, w, 3), np.uint8)
        # stage backdrop: wall gradient + floor
        hf = world.hfov()
        vf = hf / world.ASPECT
        horizon = int(h * (0.5 - (-3.0 - world.tilt) / vf))
        img[:] = (70, 60, 55)
        if 0 < horizon < h:
            img[horizon:] = (40, 50, 70)
        # vertical "pillars" every 15 deg so camera motion is visible
        for az in range(-90, 91, 15):
            x = int(w * (0.5 + (az - world.pan) / hf))
            if 0 <= x < w:
                cv2.line(img, (x, 0), (x, max(0, horizon)), (95, 85, 80), max(1, int(w / hf * 0.6)))
        for pid, (x1, y1, x2, y2) in world.ground_truth(w, h):
            p = next(pp for pp in world.people if pp.pid == pid)
            X1, Y1, X2, Y2 = int(x1 * w), int(y1 * h), int(x2 * w), int(y2 * h)
            bh = Y2 - Y1
            head_r = max(2, int(bh * 0.09))
            cx = (X1 + X2) // 2
            cv2.circle(img, (cx, Y1 + head_r), head_r, (150, 180, 220), -1)
            cv2.rectangle(img, (X1, Y1 + 2 * head_r), (X2, Y1 + int(bh * 0.55)), p.shirt, -1)
            cv2.rectangle(img, (X1 + (X2 - X1) // 6, Y1 + int(bh * 0.55)), (X2 - (X2 - X1) // 6, Y2), p.pants, -1)
        cv2.putText(img, "SIMULATOR", (8, 18), cv2.FONT_HERSHEY_SIMPLEX, 0.5, (200, 200, 200), 1, cv2.LINE_AA)
        return img


class SimDetector:
    """Ground-truth 'detector' for the simulator (YOLO does not recognise rectangles)."""
    backend = "simulator"

    def __init__(self, world: Optional[SimWorld] = None):
        self.world = world or SIM

    def detect(self, frame: np.ndarray) -> list[Detection]:
        h, w = frame.shape[:2]
        return [Detection(box, 0.9) for _pid, box in self.world.ground_truth(w, h)]
