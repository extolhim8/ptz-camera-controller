"""Cheap appearance signature: hue/saturation histograms of the upper and lower body.

Clothing colour is the strongest cue for "is this still the same person" on a stage,
and it is robust to pose. Value (brightness) is ignored so stage lighting changes matter
less. Upper body is weighted more because a pulpit often hides the legs.
"""
from __future__ import annotations

import cv2
import numpy as np

H_BINS, S_BINS = 16, 8
UPPER_W = 0.7


def _region_hist(hsv: np.ndarray) -> np.ndarray:
    if hsv.size == 0:
        return np.zeros(H_BINS * S_BINS, np.float32)
    hist = cv2.calcHist([hsv], [0, 1], None, [H_BINS, S_BINS], [0, 180, 0, 256]).flatten()
    total = float(hist.sum())
    return (hist / total).astype(np.float32) if total > 0 else hist.astype(np.float32)


def describe(frame: np.ndarray, box: tuple) -> np.ndarray:
    """box = normalised (x1, y1, x2, y2). Returns a 2*H*S float32 vector."""
    h, w = frame.shape[:2]
    x1, y1, x2, y2 = box
    bw, bh = (x2 - x1) * w, (y2 - y1) * h
    cx1, cx2 = int(x1 * w + 0.2 * bw), int(x2 * w - 0.2 * bw)
    uy1, uy2 = int(y1 * h + 0.15 * bh), int(y1 * h + 0.50 * bh)
    ly1, ly2 = int(y1 * h + 0.55 * bh), int(y1 * h + 0.90 * bh)
    cx1, cx2 = max(0, cx1), min(w, max(cx1 + 1, cx2))

    def crop(a, b):
        a, b = max(0, a), min(h, max(a + 1, b))
        return cv2.cvtColor(frame[a:b, cx1:cx2], cv2.COLOR_BGR2HSV)

    return np.concatenate([_region_hist(crop(uy1, uy2)), _region_hist(crop(ly1, ly2))])


def distance(a: np.ndarray, b: np.ndarray) -> float:
    """0 = identical .. 1 = completely different (weighted Bhattacharyya)."""
    n = H_BINS * S_BINS
    du = cv2.compareHist(a[:n], b[:n], cv2.HISTCMP_BHATTACHARYYA)
    if a[n:].sum() < 1e-6 or b[n:].sum() < 1e-6:
        return float(du)
    dl = cv2.compareHist(a[n:], b[n:], cv2.HISTCMP_BHATTACHARYYA)
    return float(UPPER_W * du + (1 - UPPER_W) * dl)


def blend(template: np.ndarray, feat: np.ndarray, alpha: float) -> np.ndarray:
    out = (1 - alpha) * template + alpha * feat
    n = H_BINS * S_BINS
    for sl in (slice(0, n), slice(n, 2 * n)):
        s = out[sl].sum()
        if s > 0:
            out[sl] /= s
    return out.astype(np.float32)
