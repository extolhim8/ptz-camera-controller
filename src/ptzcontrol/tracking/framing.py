"""Auto-framing: turn "where is the target in the picture" into pan/tilt/zoom speeds.

Design goals for a church service: calm, broadcast-like motion.
* Dead zone with hysteresis: small sways never move the camera; once it moves, it
  re-centres properly before settling.
* Looks ahead: steers by where the target will be when the camera reacts (lead_s), so it starts
  early for a runner and stops on time. For one-speed cameras it also remembers its own recent
  commands: what the camera was told but the picture doesn't show yet is taken into account, and
  the picture shift it causes itself is not mistaken for the target moving (no hunting).
* Cameras with speed levels: proportional speed with a slew-rate limit, slower when zoomed in.
* One-speed cameras (PTZ Pro 2): one smooth run until the target is centred, not a row of motor
  pulses - the camera only gets fast (~2.5x) after ~2 s of uninterrupted movement. A small
  correction is ONE step of the right length, then it waits until the picture shows the result.
* Auto-zoom only when the shot is stable; zoom out quickly if the target nears the edge.
* Lost target: if they ran out of the picture keep going that way for chase_s, else hold still;
  then (optionally) zoom out slowly to help re-acquisition.

Output speeds use camera conventions: pan + right, tilt + up, zoom + in, range [-1, 1].
"""
from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Optional

from ..config import TrackingSettings
from .target import LockState


@dataclass
class FramingCommand:
    pan: Optional[float] = 0.0
    tilt: Optional[float] = 0.0
    zoom: float = 0.0
    go_home: bool = False
    # one-speed cameras: run this axis for exactly this long (s); pan/tilt None = leave it alone
    pan_s: float = 0.0
    tilt_s: float = 0.0


class _Axis:
    def __init__(self):
        self.active = False
        self.out = 0.0
        # one-speed cameras only:
        self.runs: list = []                 # [start, end or None, direction] of our recent commands
        self.seen: Optional[tuple] = None    # (time, error) of the previous picture
        self.vel = 0.0                       # the target's own speed (widths or heights per second)
        self.ahead = 0.0                     # where it will be when the camera reacts
        self.wait_until = float("-inf")      # a step is running, or its result isn't visible yet

    def moved(self, a: float, b: float, slow: float, fast: float, ramp_s: float) -> float:
        """Picture widths our commands given between times a and b move the camera."""
        total = 0.0
        for t0, t1, d in self.runs:
            lo, hi = max(a, t0), min(b, b if t1 is None else t1)
            if hi > lo:
                turn = t0 + ramp_s
                total += d * (slow * max(0.0, min(hi, turn) - lo) + fast * max(0.0, hi - max(lo, turn)))
        return total

    def command(self, now: float, direction: float, seconds: float = 0.0) -> None:
        for run in self.runs:
            if run[1] is None or run[1] > now:
                run[1] = now
        self.runs = [x for x in self.runs if x[1] > now - 5.0]
        if direction:
            self.runs.append([now, now + seconds if seconds else None, 1.0 if direction > 0 else -1.0])


class AutoFramer:
    def __init__(self, cfg: TrackingSettings):
        self.cfg = cfg
        self._x, self._y, self._z = _Axis(), _Axis(), _Axis()
        self._stable_since: Optional[float] = None
        self._home_sent = False

    def reset(self) -> None:
        self._x, self._y, self._z = _Axis(), _Axis(), _Axis()
        self._stable_since = None

    def _slew(self, ax: _Axis, want: float, dt: float) -> float:
        accel = self.cfg.accel
        # decelerate faster than we accelerate: stopping should feel decisive
        limit = (accel * 2.0 if abs(want) < abs(ax.out) else accel) * dt
        ax.out += max(-limit, min(limit, want - ax.out))
        if abs(ax.out) < 0.01 and want == 0.0:
            ax.out = 0.0
        return ax.out

    def _axis(self, ax: _Axis, err: float, dz: float, gain: float, vmax: float) -> float:
        a = abs(err)
        if not ax.active and a > dz:
            ax.active = True
        elif ax.active and a < dz * 0.35:
            ax.active = False
        if not ax.active:
            return 0.0
        v = gain * err
        if a > 0.33:            # near the edge: hurry
            v *= 1.5
        return max(-vmax, min(vmax, v))

    # PTZ Pro 2, picture widths (heights) per second at the widest zoom, measured 2026-12-12 with
    # feel_test --follow: pan slow for the first ~2 s of a run, then twice as fast
    PAN_SPEED, PAN_FAST, RAMP_S = 0.13, 0.25, 2.0
    TILT_SPEED = 0.37

    @staticmethod
    def _zoomed(zoom_norm: Optional[float]) -> float:
        """How much faster the picture moves than at the widest zoom (the camera slows itself)."""
        z = max(0.0, min(1.0, zoom_norm or 0.0))
        return (1.0 - 0.47 * z) * (1.0 + 8.5 * z)

    def _look_ahead(self, ax: _Axis, err: float, slow: float, fast: float, now: float,
                    use_vel: bool = True) -> float:
        """The error we will have when a command given now takes effect, if we do nothing new."""
        lead = self.cfg.lead_s
        if ax.seen is not None and now > ax.seen[0]:
            t, e = ax.seen
            dt = min(0.5, now - t)
            own = ax.moved(t - lead, now - lead, slow, fast, self.RAMP_S)    # shift we caused ourselves
            ax.vel += (1.0 - math.exp(-dt / 0.2)) * ((err - e + own) / dt - ax.vel)
        ax.seen = (now, err)
        vel = 0.0 if not use_vel or abs(ax.vel) < 0.03 else max(-1.0, min(1.0, ax.vel))     # small wobbles don't count
        ax.ahead = err + vel * lead - ax.moved(now - lead, now, slow, fast, self.RAMP_S)
        return ax.ahead

    def _one_speed(self, ax: _Axis, dz: float, speed: float, now: float,
                   small_ok: bool = True) -> tuple[Optional[float], float]:
        """One-speed motor -> (velocity, seconds). seconds 0 = keep running until told otherwise."""
        err, full = ax.ahead, self.cfg.max_speed
        if ax.out:                                        # running: until they will be centred
            if err * ax.out > 0:
                return ax.out, 0.0
            ax.out = 0.0
            ax.command(now, 0.0)
            ax.wait_until = now + self.cfg.lead_s
            return 0.0, 0.0
        d = full if err > 0 else -full
        need = abs(err) / speed                           # seconds of movement to centre them
        if need > 0.5 and abs(err) > dz:
            ax.out = d
            ax.command(now, d)
            return d, 0.0
        if now < ax.wait_until:
            return None, 0.0
        if abs(err) <= dz or not small_ok:
            return 0.0, 0.0
        step = max(0.09, need)                            # 0.09 s = the smallest step that always moves
        ax.wait_until = now + step + self.cfg.lead_s + 0.25     # ... until its result is surely visible
        ax.command(now, d, step)
        return d, step

    def update(self, box, state: LockState, lost_for: float, zoom_norm: Optional[float],
               dt: float, now: float, auto_zoom: bool, vel: tuple = (0.0, 0.0),
               one_speed: bool = False) -> FramingCommand:
        """``vel``: how fast the target moves in the picture (widths, heights per second)."""
        cfg = self.cfg
        cmd = FramingCommand()
        zoom_factor = 1.0
        if zoom_norm is not None:
            zoom_factor = 1.0 - 0.6 * max(0.0, min(1.0, zoom_norm))   # gentler when zoomed in

        if box is not None and state == LockState.LOCKED:
            self._home_sent = False
            x1, y1, x2, y2 = (float(v) for v in box)
            h = y2 - y1
            cx = (x1 + x2) / 2
            face_y = y1 + 0.12 * h                  # roughly eye level of a standing/upper-body box
            ex = cx - 0.5
            ey = face_y - cfg.headroom
            if one_speed:
                k = self._zoomed(zoom_norm)
                calm = max(0.4, min(2.5, 1.5 / max(0.1, cfg.gain)))     # "how quickly it reacts"
                far = max(0.0, min(1.0, ((zoom_norm or 0.0) - 0.2) / 0.19))     # no fast phase seen at 4.5x
                fast = self.PAN_FAST + (self.PAN_SPEED - self.PAN_FAST) * far
                self._look_ahead(self._x, ex, self.PAN_SPEED * k, fast * k, now)
                self._look_ahead(self._y, ey, self.TILT_SPEED * k, self.TILT_SPEED * k, now,
                                 use_vel=False)        # people hardly move up or down: stay calm
                cmd.pan, cmd.pan_s = self._one_speed(self._x, cfg.deadzone_x * calm, self.PAN_SPEED * k, now)
                # (a small tilt step would brake a pan run: it waits until the run is over)
                v, cmd.tilt_s = self._one_speed(self._y, cfg.deadzone_y * calm, self.TILT_SPEED * k, now,
                                                small_ok=not self._x.out)
                cmd.tilt = None if v is None else -v
            else:
                # small wobbles don't count
                lead = [0.0 if abs(v) < 0.03 else max(-0.35, min(0.35, v * cfg.lead_s)) for v in vel]
                self._x.ahead = ex + lead[0]
                want_x = self._axis(self._x, ex + lead[0], cfg.deadzone_x, cfg.gain * zoom_factor, cfg.max_speed)
                want_y = self._axis(self._y, ey + lead[1], cfg.deadzone_y, cfg.gain * zoom_factor, cfg.max_speed)
                cmd.pan = self._slew(self._x, want_x, dt)
                cmd.tilt = -self._slew(self._y, want_y, dt)   # target low in frame -> tilt down

            want_z = 0.0
            if auto_zoom:
                centred = abs(ex) < 0.12 and abs(ey) < 0.15
                if centred:
                    self._stable_since = self._stable_since or now
                else:
                    self._stable_since = None
                touching = x1 < 0.02 or x2 > 0.98 or (y1 < 0.02 and h < 0.95)
                ez = cfg.zoom_target_height - h
                if abs(ex) > 0.32 or touching:
                    want_z = -cfg.zoom_max_speed          # losing them: widen now
                elif self._stable_since is not None and now - self._stable_since > 0.6:
                    want_z = self._axis(self._z, ez, cfg.zoom_deadzone, cfg.zoom_gain, cfg.zoom_max_speed)
                if zoom_norm is not None:
                    if want_z > 0 and zoom_norm >= cfg.auto_zoom_max:
                        want_z = 0.0
                    if want_z < 0 and zoom_norm <= cfg.auto_zoom_min:
                        want_z = 0.0
            cmd.zoom = self._slew(self._z, want_z, dt)
            return cmd

        # ---- no target: stop pan/tilt smoothly, maybe zoom out to search
        self._stable_since = None
        gone, full = self._x.ahead, cfg.max_speed             # where they were heading
        if state == LockState.LOST and lost_for < cfg.chase_s and abs(gone) > 0.4:
            d = full if gone > 0 else -full
            if one_speed and self._x.out != d:
                self._x.command(now, d)
            cmd.pan = self._x.out = d                          # run after them
        elif one_speed:
            if self._x.out:
                self._x.command(now, 0.0)
            self._x.out = 0.0
        else:
            cmd.pan = self._slew(self._x, 0.0, dt * 3)
        self._x.seen = self._y.seen = None                     # (no speed estimate across the gap)
        if one_speed:
            if self._y.out:
                self._y.command(now, 0.0)
            self._y.out = 0.0
        else:
            cmd.tilt = -self._slew(self._y, 0.0, dt * 3)
        want_z = 0.0
        if state == LockState.LOST and auto_zoom and cfg.lost_zoom_out_s > 0 and lost_for >= cfg.lost_zoom_out_s:
            if zoom_norm is None or zoom_norm > cfg.search_zoom:
                want_z = -min(0.25, cfg.zoom_max_speed)
        cmd.zoom = self._slew(self._z, want_z, dt)
        if (state == LockState.LOST and cfg.lost_home_s > 0 and lost_for >= cfg.lost_home_s
                and not self._home_sent):
            self._home_sent = True
            cmd.go_home = True
        return cmd
