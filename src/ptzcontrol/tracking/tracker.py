"""Multi-person tracker: gives each person a stable ID across frames.

SORT-style: predict each track with a constant-velocity model, associate detections by a
cost mixing box overlap (IoU / centre distance) and clothing appearance, then greedy-match.
Greedy is plenty for the < 20 people a stage camera sees and avoids a scipy dependency.

Camera motion: while the PTZ pans, everybody shifts in the image. ``update(..., shift=)``
accepts the expected global image shift (from the pan/tilt velocity) to keep IDs stable.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Optional

import numpy as np

from . import appearance


def iou(a, b) -> float:
    ix1, iy1, ix2, iy2 = max(a[0], b[0]), max(a[1], b[1]), min(a[2], b[2]), min(a[3], b[3])
    inter = max(0.0, ix2 - ix1) * max(0.0, iy2 - iy1)
    if inter <= 0:
        return 0.0
    ua = (a[2] - a[0]) * (a[3] - a[1]) + (b[2] - b[0]) * (b[3] - b[1]) - inter
    return inter / ua if ua > 0 else 0.0


@dataclass
class Track:
    id: int
    box: np.ndarray                     # normalised x1, y1, x2, y2
    score: float
    feat: Optional[np.ndarray]
    born: float
    last_seen: float
    vel: np.ndarray = field(default_factory=lambda: np.zeros(4, np.float32))
    hits: int = 1
    misses: int = 0

    @property
    def cx(self) -> float:
        return float((self.box[0] + self.box[2]) / 2)

    @property
    def cy(self) -> float:
        return float((self.box[1] + self.box[3]) / 2)

    @property
    def w(self) -> float:
        return float(self.box[2] - self.box[0])

    @property
    def h(self) -> float:
        return float(self.box[3] - self.box[1])

    def confirmed(self, min_hits: int) -> bool:
        return self.hits >= min_hits

    def visible(self) -> bool:
        return self.misses == 0


class MultiTracker:
    def __init__(self, max_age_s: float = 1.5, min_hits: int = 2, app_weight: float = 0.35,
                 gate: float = 0.75):
        self.max_age_s = max_age_s
        self.min_hits = min_hits
        self.app_weight = app_weight
        self.gate = gate
        self.tracks: list[Track] = []
        self._next_id = 1
        self._last_t: Optional[float] = None

    def reset(self) -> None:
        self.tracks.clear()
        self._last_t = None

    def _cost(self, trk: Track, pred: np.ndarray, box, feat) -> float:
        ov = iou(pred, box)
        # centre distance relative to the person's size handles fast motion when IoU is 0
        tw, th = max(1e-3, pred[2] - pred[0]), max(1e-3, pred[3] - pred[1])
        dx = ((box[0] + box[2]) - (pred[0] + pred[2])) / 2 / tw
        dy = ((box[1] + box[3]) - (pred[1] + pred[3])) / 2 / th
        dist = min(1.0, (dx * dx + dy * dy) ** 0.5 / 1.5)
        hb, ht = box[3] - box[1], pred[3] - pred[1]
        size = min(1.0, abs(hb - ht) / max(hb, ht, 1e-3))
        geo = 0.5 * (1 - ov) + 0.35 * dist + 0.15 * size
        if feat is None or trk.feat is None:
            return geo
        app = appearance.distance(trk.feat, feat)
        return (1 - self.app_weight) * geo + self.app_weight * app

    def update(self, boxes: list, feats: list, t: float, scores: Optional[list] = None,
               shift: tuple = (0.0, 0.0)) -> list[Track]:
        dt = 0.0 if self._last_t is None else max(0.0, min(0.5, t - self._last_t))
        self._last_t = t
        scores = scores or [1.0] * len(boxes)
        sx, sy = shift
        preds = []
        for trk in self.tracks:
            p = trk.box + trk.vel * dt
            p = p + np.array([sx, sy, sx, sy], np.float32)
            preds.append(p)

        pairs = []
        for i, trk in enumerate(self.tracks):
            for j, box in enumerate(boxes):
                c = self._cost(trk, preds[i], box, feats[j] if feats else None)
                if c < self.gate:
                    pairs.append((c, i, j))
        pairs.sort()
        used_t, used_d = set(), set()
        for c, i, j in pairs:
            if i in used_t or j in used_d:
                continue
            used_t.add(i)
            used_d.add(j)
            trk = self.tracks[i]
            nb = np.asarray(boxes[j], np.float32)
            if dt > 0:
                inst = (nb - trk.box - np.array([sx, sy, sx, sy], np.float32)) / dt
                a = 1.0 - float(np.exp(-dt / 0.16))          # the same memory at any picture rate
                trk.vel = (1 - a) * trk.vel + a * np.clip(inst, -2.0, 2.0)
            trk.box = nb
            trk.score = scores[j]
            trk.hits += 1
            trk.misses = 0
            trk.last_seen = t
            f = feats[j] if feats else None
            if f is not None:
                trk.feat = f if trk.feat is None else appearance.blend(trk.feat, f, 0.15)

        for i, trk in enumerate(self.tracks):
            if i not in used_t:
                trk.misses += 1
                trk.box = preds[i]
                trk.vel *= float(np.exp(-dt / 0.23))
        for j, box in enumerate(boxes):
            if j not in used_d:
                self.tracks.append(Track(self._next_id, np.asarray(box, np.float32), scores[j],
                                         feats[j] if feats else None, t, t))
                self._next_id += 1
        self.tracks = [k for k in self.tracks if t - k.last_seen <= self.max_age_s]
        return self.tracks

    def visible_confirmed(self) -> list[Track]:
        return [k for k in self.tracks if k.visible() and k.confirmed(self.min_hits)]
