"""ZoomModel - where is the zoom lens *right now*?

Cameras like the PTZ Pro 2 only offer absolute zoom ("go to 640") and report the *target*,
not the live lens position. To zoom smoothly while a button is held and stop exactly when
it is released, the controller:

1. sends ONE command to the far end of the range (the lens moves at its own smooth speed),
2. predicts the lens position from the measured motor timing (this model),
3. on release sends "go to <predicted position>", which stops the lens there.

Inside the PTZ Pro 2's "sticky" zone a moving lens ignores new targets, so there the controller
sends short hops, each one while the hop before is still running (``pending``).

The model is a piecewise-linear time<->position curve per direction, measured by
``probe_camera.py --speed`` (zoom_timing). Unmeasured defaults are linear.
"""
from __future__ import annotations

import bisect
from dataclasses import dataclass, field
from typing import Optional


@dataclass
class ZoomCurve:
    """Seconds needed to travel from the range start to each knot position (monotonic)."""
    positions: list = field(default_factory=list)
    seconds: list = field(default_factory=list)

    @classmethod
    def linear(cls, lo: float, hi: float, full_s: float) -> "ZoomCurve":
        return cls([lo, hi], [0.0, max(0.05, full_s)])

    @classmethod
    def from_knots(cls, knots: list) -> "ZoomCurve":
        """knots: [[position, seconds_from_start], ...] in travel order."""
        pts = sorted((float(p), float(s)) for p, s in knots)
        return cls([p for p, _ in pts], [s for _, s in pts])

    def time_at(self, pos: float) -> float:
        p, s = self.positions, self.seconds
        if pos <= p[0]:
            return s[0]
        if pos >= p[-1]:
            return s[-1]
        i = bisect.bisect_right(p, pos) - 1
        f = (pos - p[i]) / (p[i + 1] - p[i])
        return s[i] + f * (s[i + 1] - s[i])

    def pos_at(self, t: float) -> float:
        p, s = self.positions, self.seconds
        if t <= s[0]:
            return p[0]
        if t >= s[-1]:
            return p[-1]
        i = bisect.bisect_right(s, t) - 1
        f = (t - s[i]) / max(1e-9, s[i + 1] - s[i])
        return p[i] + f * (p[i + 1] - p[i])


class ZoomModel:
    def __init__(self, lo: int, hi: int, in_curve: Optional[ZoomCurve] = None,
                 out_curve: Optional[ZoomCurve] = None, latency_s: float = 0.08, pos: Optional[float] = None,
                 start_in_s: float = 0.0, start_out_s: float = 0.0, sticky_below: Optional[float] = None,
                 chain_in_s: float = 0.0, chain_out_s: float = 0.0):
        self.lo, self.hi = float(lo), float(hi)
        self.in_curve = in_curve or ZoomCurve.linear(lo, hi, 4.0)
        # out curve is expressed as travel from hi towards lo: positions mirrored
        self.out_curve = out_curve or ZoomCurve.linear(lo, hi, 4.0)
        self.latency_s = latency_s
        # the lens sits still this long after a command from rest (or a reversal) before moving;
        # 0 when the curves already include it (older, latency-inclusive knots)
        self.start_in_s = start_in_s
        self.start_out_s = start_out_s
        # time lost (slowing down + speeding up) when the lens goes on to a queued target
        self.chain_in_s = chain_in_s
        self.chain_out_s = chain_out_s
        self.pos = float(lo if pos is None else pos)
        self.target = self.pos
        # "Sticky" cameras (PTZ Pro 2): below this zoom a MOVING lens ignores new targets. The camera
        # keeps only the latest one and goes there once the lens stops or leaves the zone.
        self.sticky_below = sticky_below
        self.pending: Optional[float] = None
        self._t: Optional[float] = None
        self._hold_until = float("-inf")

    @staticmethod
    def _dir(a: float, b: float) -> int:
        return 0 if abs(b - a) < 0.5 else (1 if b > a else -1)

    def locked(self) -> bool:
        """The lens is moving inside the sticky zone: a new target would have to wait."""
        return self.sticky_below is not None and self.pos < self.sticky_below and \
            self._dir(self.pos, self.target) != 0

    def heading(self) -> float:
        """Where the lens will finally come to rest."""
        return self.target if self.pending is None else self.pending

    def eta(self, now: float) -> float:
        """Seconds until the lens reaches its current target (0 = it is there)."""
        self.update(now)
        if self._dir(self.pos, self.target) == 0:
            return 0.0
        return max(0.0, self._hold_until - now) + self.travel(self.pos, self.target)

    def resync(self, pos: float, now: float) -> None:
        """The camera moved the lens by itself (preset): it is at ``pos`` now."""
        self.update(now)
        self.pos = self.target = max(self.lo, min(self.hi, float(pos)))
        self.pending = None

    def command(self, target: float, now: float, force: bool = False) -> None:
        """A "go to target" was sent to the camera (``force``: it takes effect at once anyway)."""
        self.update(now)
        target = max(self.lo, min(self.hi, float(target)))
        if self.locked() and not force:
            self.pending = None if abs(target - self.target) < 0.5 else target
            return
        self.pending = None
        new = self._dir(self.pos, target)
        moving = self._dir(self.pos, self.target)
        self.target = target
        if new and new != moving and now >= self._hold_until:
            self._hold_until = now + (self.start_in_s if new > 0 else self.start_out_s)

    def travel(self, a: float, b: float) -> float:
        """Seconds the moving lens needs from a to b."""
        if b > a:
            return self.in_curve.time_at(b) - self.in_curve.time_at(a)
        mirror = self.lo + self.hi
        return self.out_curve.time_at(mirror - b) - self.out_curve.time_at(mirror - a)

    def update(self, now: float) -> float:
        if self._t is None:
            self._t = now
        t, self._t = self._t, now
        for _ in range(4):                       # (a step can end one hop and start the queued one)
            d = self._dir(self.pos, self.target)
            if d:
                dt = now - max(t, self._hold_until)
                if dt <= 0:
                    break
                stop = self.target
                if self.pending is not None and d > 0 and self.pos < self.sticky_below < stop:
                    stop = self.sticky_below     # from here on the camera obeys the pending target
                need = self.travel(self.pos, stop)
                if dt < need:
                    self.pos = self._advance(self.pos, self.target, dt)
                    break
                t = now - (dt - need)
                self.pos = float(stop)
            if self.pending is None or self.locked():
                break
            # the lens has stopped (or left the zone): now the camera follows the queued target. In the
            # same direction it goes on with no visible pause (feel_test --zoomchain 2026-12-12)
            stopped = self._dir(self.pos, self.target) == 0
            self.target, self.pending = self.pending, None
            new = self._dir(self.pos, self.target)
            if new and d and new != d:
                self._hold_until = t + (self.start_in_s if new > 0 else self.start_out_s)
            elif new and stopped:
                self._hold_until = t + (self.chain_in_s if new > 0 else self.chain_out_s)
        return self.pos

    def predict(self, now: float, ahead: float = 0.0) -> float:
        """Position at now + ahead without changing the state."""
        self.update(now)
        ahead = max(0.0, ahead - max(0.0, self._hold_until - now))
        return self._advance(self.pos, self.target, ahead) if ahead > 0 else self.pos

    def _advance(self, pos: float, target: float, dt: float) -> float:
        if target > pos:      # zooming in: walk along the in-curve
            t0 = self.in_curve.time_at(pos)
            return min(target, self.in_curve.pos_at(t0 + dt))
        # zooming out: the out-curve is "seconds from hi"; mirror positions
        mirror = self.lo + self.hi
        t0 = self.out_curve.time_at(mirror - pos)
        return max(target, mirror - self.out_curve.pos_at(t0 + dt))

    def hop_target(self, pos: float, direction: int, seconds: float) -> float:
        """Where a glide starting at ``pos`` would be after ``seconds`` of travel."""
        if direction > 0:
            c = self.in_curve
            return min(self.hi, c.pos_at(c.time_at(pos) + seconds))
        mirror = self.lo + self.hi
        c = self.out_curve
        return max(self.lo, mirror - c.pos_at(c.time_at(mirror - pos) + seconds))

    def settled(self) -> bool:
        return self.pending is None and abs(self.pos - self.target) < 0.5

    def normalized(self) -> float:
        return 0.0 if self.hi == self.lo else (self.pos - self.lo) / (self.hi - self.lo)
