"""Who are we following? - target lock that does not get confused by crowds.

Rules (the "intelligent" part):
1. Once locked, we follow that track ID. Other people appearing never steal the lock.
2. A long-term appearance template (clothing colours) is captured at lock time and only
   updated while we are confident. If the tracked ID suddenly looks like a different
   person (ID swap when people cross), we drop it instead of following the wrong person.
3. When the target disappears (walks behind someone, leaves the frame), we HOLD and look
   for the same appearance for ``reacquire_s`` seconds - preferring people near where the
   target was last seen. We never auto-switch to a different-looking person unless the
   operator enabled ``repick_after_lost_s``.
4. The operator can always click a person / cycle with Tab to choose explicitly.
"""
from __future__ import annotations

import logging
from enum import Enum
from typing import Optional

import numpy as np

from ..config import TrackingSettings
from . import appearance
from .tracker import Track

log = logging.getLogger(__name__)


class LockState(str, Enum):
    IDLE = "idle"          # no target selected
    LOCKED = "locked"      # following the target
    LOST = "lost"          # target not visible; holding and re-acquiring by appearance


class TargetLock:
    SWAP_S = 0.3           # looks like someone else for this long -> it is someone else
    COAST_S = 0.35         # not detected for this long at most: go on with the predicted position

    def __init__(self, cfg: TrackingSettings):
        self.cfg = cfg
        self.state = LockState.IDLE
        self.target_id: Optional[int] = None
        self.template: Optional[np.ndarray] = None
        self.last_box: Optional[np.ndarray] = None
        self.lost_since: Optional[float] = None
        self._suspect: Optional[float] = None     # since when the target looks different
        self._now = 0.0
        self.manual = False            # chosen by the operator (vs auto-picked)
        self.events: list[str] = []    # human-readable log for the UI

    # ---------------------------------------------------------------- operator actions
    def clear(self) -> None:
        self.state = LockState.IDLE
        self.target_id = None
        self.template = None
        self.last_box = None
        self.lost_since = None
        self._suspect = None
        self.manual = False

    def lock(self, trk: Track, manual: bool = True) -> None:
        self.state = LockState.LOCKED
        self.target_id = trk.id
        self.template = None if trk.feat is None else trk.feat.copy()
        self.last_box = trk.box.copy()
        self.lost_since = None
        self._suspect = None
        self.manual = manual
        self._event(f"{'Locked' if manual else 'Auto-picked'} person #{trk.id}")

    def select_at(self, x: float, y: float, tracks: list[Track]) -> bool:
        """Lock the person under a click (normalised coords). Smallest containing box wins."""
        hits = [t for t in tracks if t.visible() and t.box[0] <= x <= t.box[2] and t.box[1] <= y <= t.box[3]]
        if not hits:
            # allow a near-miss click
            near = sorted((abs(t.cx - x) + abs(t.cy - y), t) for t in tracks if t.visible())
            hits = [near[0][1]] if near and near[0][0] < 0.12 else []
        if not hits:
            return False
        self.lock(min(hits, key=lambda t: t.w * t.h), manual=True)
        return True

    def select_id(self, track_id: int, tracks: list[Track]) -> bool:
        for t in tracks:
            if t.id == track_id:
                self.lock(t, manual=True)
                return True
        return False

    def cycle(self, tracks: list[Track], direction: int = 1) -> bool:
        cands = sorted((t for t in tracks if t.visible()), key=lambda t: t.cx)
        if not cands:
            return False
        ids = [t.id for t in cands]
        if self.target_id in ids:
            idx = (ids.index(self.target_id) + direction) % len(ids)
        else:
            idx = 0 if direction > 0 else len(ids) - 1
        self.lock(cands[idx], manual=True)
        return True

    # ---------------------------------------------------------------- per-frame update
    def _eligible(self, tracks: list[Track], min_hits: int) -> list[Track]:
        return [t for t in tracks if t.visible() and t.confirmed(min_hits) and t.h >= self.cfg.min_person_height]

    def _pick(self, cands: list[Track]) -> Optional[Track]:
        if not cands:
            return None
        pol = self.cfg.select_policy
        if pol == "largest":
            return max(cands, key=lambda t: t.h)
        if pol == "center":
            return min(cands, key=lambda t: abs(t.cx - 0.5))
        return max(cands, key=lambda t: t.h * (1.2 - abs(t.cx - 0.5)))

    def update(self, tracks: list[Track], now: float, auto_pick: bool, min_hits: int = 2) -> Optional[Track]:
        by_id = {t.id: t for t in tracks}
        self._now = now

        if self.state == LockState.IDLE:
            if auto_pick:
                pick = self._pick(self._eligible(tracks, min_hits))
                if pick is not None:
                    self.lock(pick, manual=False)
                    return pick
            return None

        trk = by_id.get(self.target_id) if self.target_id is not None else None
        if trk is not None and not trk.visible() and self.state == LockState.LOCKED and \
                now - trk.last_seen <= self.COAST_S:
            return trk          # brief occlusion / missed detection: coast on the prediction
        if trk is not None and trk.visible():
            if self._identity_ok(trk):
                self.state = LockState.LOCKED
                self.last_box = trk.box.copy()
                self.lost_since = None
                return trk
            self._event(f"Person #{trk.id} no longer looks like the target - holding")
            self.target_id = None

        # ---- target not visible
        if self.state != LockState.LOST:
            self.state = LockState.LOST
            self.lost_since = now
            self._event("Target lost - holding position, searching by appearance")
        lost_for = now - (self.lost_since or now)
        found = self._reacquire(tracks, lost_for, min_hits)
        if found is not None:
            self.target_id = found.id
            self.state = LockState.LOCKED
            self.last_box = found.box.copy()
            self.lost_since = None
            self._suspect = None
            self._event(f"Re-acquired target as #{found.id}")
            return found
        if self.cfg.repick_after_lost_s > 0 and lost_for >= self.cfg.repick_after_lost_s and auto_pick:
            pick = self._pick(self._eligible(tracks, min_hits))
            if pick is not None:
                self.lock(pick, manual=False)
                return pick
        return None

    def _identity_ok(self, trk: Track) -> bool:
        if self.template is None or trk.feat is None:
            if self.template is None and trk.feat is not None:
                self.template = trk.feat.copy()
            return True
        d = appearance.distance(self.template, trk.feat)
        if d > self.cfg.appearance_threshold * 1.25:
            if self._suspect is None:
                self._suspect = self._now
            return self._now - self._suspect < self.SWAP_S - 1e-6
        self._suspect = None
        if d < self.cfg.appearance_threshold * 0.6:
            self.template = appearance.blend(self.template, trk.feat, 0.05)   # slow adaptation
        return True

    def _reacquire(self, tracks: list[Track], lost_for: float, min_hits: int) -> Optional[Track]:
        if self.template is None or lost_for > self.cfg.reacquire_s:
            return None
        best, best_score = None, 1e9
        thr = self.cfg.appearance_threshold
        for t in tracks:
            if not t.visible() or t.feat is None or t.hits < min_hits:
                continue
            d = appearance.distance(self.template, t.feat)
            near = 1.0
            if self.last_box is not None:
                lc = ((self.last_box[0] + self.last_box[2]) / 2, (self.last_box[1] + self.last_box[3]) / 2)
                near = min(1.0, abs(t.cx - lc[0]) + abs(t.cy - lc[1]))
            # close to the last position: normal threshold; far away: stricter
            limit = thr if near < 0.35 else thr * 0.75
            score = d + 0.25 * near
            if d < limit and score < best_score:
                best, best_score = t, score
        return best

    def _event(self, msg: str) -> None:
        log.info(msg)
        self.events.append(msg)
        del self.events[:-20]
