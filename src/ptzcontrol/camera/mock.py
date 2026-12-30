"""Simulated PTZ camera + a tiny virtual stage.

Used for unit tests and "demo mode" (run the app without hardware):
    python -m ptzcontrol --mock

``MockCamera`` behaves like a UVC PTZ camera: relative moves keep going until a 0 (stop)
arrives - exactly the failure mode we must guard against - and absolute moves travel at a
finite motor speed. ``SimWorld`` places a few people on a stage; ``video.sim.SimSource``
renders what the mock camera sees so the whole tracking loop can be exercised offline.
"""
from __future__ import annotations

import math
import random
import threading
import time
from dataclasses import dataclass
from typing import Callable, Optional

from .base import Axis, CameraInfo, Capabilities, PTZCamera, Range

# Raw-unit model loosely based on a 10x UVC PTZ camera (pan/tilt in degrees).
PAN_RANGE = Range(-170, 170, 1, 0)
TILT_RANGE = Range(-30, 90, 1, 0)
ZOOM_RANGE = Range(100, 1000, 1, 100)
FOCUS_RANGE = Range(0, 255, 1, 0, can_auto=True)
PAN_REL = Range(-24, 24, 1, 0)
TILT_REL = Range(-20, 20, 1, 0)
ZOOM_REL = Range(-7, 7, 1, 0)
FOCUS_REL = Range(-7, 7, 1, 0)

PHYSICAL = {}   # filled below: physical travel limits, independent of what caps advertise

DEG_PER_SPEED_UNIT = 2.5     # pan/tilt deg/s per relative speed unit
ZOOM_PER_SPEED_UNIT = 40.0   # zoom units/s per relative speed unit
ABS_MOTOR_DEG_S = 90.0       # absolute moves travel at this rate
ABS_ZOOM_UNITS_S = 600.0


@dataclass
class SimPerson:
    pid: int
    az: float                 # degrees (world pan)
    el: float                 # degrees of the person's vertical centre
    height_deg: float
    shirt: tuple              # BGR
    pants: tuple
    vx: float = 0.0           # deg/s
    target_az: float = 0.0
    visible: bool = True


class SimWorld:
    """A stage with people walking left/right. Thread-safe enough for a simulator."""

    HFOV_WIDE = 70.0
    HFOV_TELE = 7.0
    ASPECT = 16 / 9

    def __init__(self, n_people: int = 3, seed: int = 7):
        self.rng = random.Random(seed)
        self.lock = threading.Lock()
        self.pan = 0.0
        self.tilt = 0.0
        self.zoom = float(ZOOM_RANGE.min)
        palette = [((40, 40, 200), (40, 40, 40)), ((200, 120, 30), (60, 50, 40)),
                   ((40, 170, 40), (90, 90, 90)), ((180, 40, 160), (30, 30, 30)),
                   ((30, 200, 220), (80, 60, 30)), ((220, 220, 220), (20, 20, 70))]
        self.people: list[SimPerson] = []
        for i in range(n_people):
            shirt, pants = palette[i % len(palette)]
            az = -20 + 20 * i
            self.people.append(SimPerson(i + 1, az, 2.0, 9.0 + self.rng.uniform(-1, 1), shirt, pants,
                                         target_az=az))
        self._last = time.monotonic()
        self.paused = False

    def hfov(self) -> float:
        t = ZOOM_RANGE.normalize(self.zoom)
        # zoom is optical: fov shrinks ~ 1/magnification
        mag = 1 + t * (self.HFOV_WIDE / self.HFOV_TELE - 1)
        return self.HFOV_WIDE / mag

    def step(self, now: Optional[float] = None) -> None:
        now = time.monotonic() if now is None else now
        dt = min(0.2, max(0.0, now - self._last))
        self._last = now
        if self.paused:
            return
        with self.lock:
            for p in self.people:
                if abs(p.target_az - p.az) < 0.5:
                    if self.rng.random() < 0.02:
                        p.target_az = self.rng.uniform(-45, 45)
                speed = 6.0
                d = p.target_az - p.az
                p.vx = max(-speed, min(speed, d * 2))
                p.az += p.vx * dt

    def ground_truth(self, width: int, height: int) -> list[tuple[int, tuple[float, float, float, float]]]:
        """Visible person boxes in normalised image coords [(pid, (x1,y1,x2,y2))]."""
        hf = self.hfov()
        vf = hf / self.ASPECT
        out = []
        with self.lock:
            for p in self.people:
                if not p.visible:
                    continue
                cx = 0.5 + (p.az - self.pan) / hf
                cy = 0.5 - (p.el - self.tilt) / vf
                h = p.height_deg / vf
                w = p.height_deg * 0.38 / hf
                x1, y1, x2, y2 = cx - w / 2, cy - h / 2, cx + w / 2, cy + h / 2
                if x2 < 0 or x1 > 1 or y2 < 0 or y1 > 1:
                    continue
                vis = (min(x2, 1) - max(x1, 0)) * (min(y2, 1) - max(y1, 0)) / max(1e-6, w * h)
                if vis < 0.35:
                    continue
                out.append((p.pid, (max(0.0, x1), max(0.0, y1), min(1.0, x2), min(1.0, y2))))
        return out


SIM = SimWorld()
PHYSICAL.update({Axis.PAN: PAN_RANGE, Axis.TILT: TILT_RANGE, Axis.ZOOM: ZOOM_RANGE, Axis.FOCUS: FOCUS_RANGE})


class MockCamera(PTZCamera):
    def __init__(self, name: str = "Simulated PTZ", world: Optional[SimWorld] = None,
                 clock: Callable[[], float] = time.monotonic):
        self.info = CameraInfo(id="mock:0", name=name, backend="mock", model="Simulated PTZ camera")
        self.caps = Capabilities(
            absolute={Axis.PAN: PAN_RANGE, Axis.TILT: TILT_RANGE, Axis.ZOOM: ZOOM_RANGE, Axis.FOCUS: FOCUS_RANGE},
            relative={Axis.PAN: PAN_REL, Axis.TILT: TILT_REL, Axis.ZOOM: ZOOM_REL, Axis.FOCUS: FOCUS_REL},
            combined_pantilt=True,
            readable={Axis.PAN, Axis.TILT, Axis.ZOOM, Axis.FOCUS},
            image={"brightness": Range(0, 255, 1, 128)},
        )
        self.world = world or SIM
        self.clock = clock
        self.pos = {Axis.PAN: 0.0, Axis.TILT: 0.0, Axis.ZOOM: float(ZOOM_RANGE.min), Axis.FOCUS: 0.0}
        self.rel = {ax: 0 for ax in self.pos}
        self.target: dict = {}
        self.auto_focus = True
        self.image = {"brightness": 128}
        self.log: list[tuple] = []     # (time, command, args) - inspected by tests
        self.opened = False
        self._last = clock()
        self.fail_next = 0             # tests: make the next N calls raise
        self.abs_zoom_rate = ABS_ZOOM_UNITS_S

    # ------------------------------------------------------------------ physics
    def _advance(self) -> None:
        now = self.clock()
        dt = max(0.0, now - self._last)
        self._last = now
        for ax in self.pos:
            rng = PHYSICAL[ax]
            if self.rel[ax]:
                unit = ZOOM_PER_SPEED_UNIT if ax in (Axis.ZOOM, Axis.FOCUS) else DEG_PER_SPEED_UNIT
                self.pos[ax] += self.rel[ax] * unit * dt
            elif ax in self.target:
                rate = self.abs_zoom_rate if ax in (Axis.ZOOM, Axis.FOCUS) else ABS_MOTOR_DEG_S
                d = self.target[ax] - self.pos[ax]
                stepv = math.copysign(min(abs(d), rate * dt), d)
                self.pos[ax] += stepv
                if abs(self.target[ax] - self.pos[ax]) < 1e-6:
                    del self.target[ax]
            self.pos[ax] = max(rng.min, min(rng.max, self.pos[ax]))
        w = self.world
        with w.lock:
            w.pan, w.tilt, w.zoom = self.pos[Axis.PAN], self.pos[Axis.TILT], self.pos[Axis.ZOOM]

    def _record(self, cmd: str, *args) -> None:
        if self.fail_next > 0:
            self.fail_next -= 1
            raise OSError("simulated USB failure")
        self.log.append((self.clock(), cmd, args))

    # ------------------------------------------------------------------ API
    def open(self) -> None:
        self.opened = True
        self._last = self.clock()

    def close(self) -> None:
        self.opened = False

    def get_abs(self, axis: Axis) -> Optional[int]:
        self._advance()
        return int(round(self.pos[axis]))

    def set_abs(self, axis: Axis, value: int) -> None:
        self._advance()
        self._record("abs", axis, int(value))
        self.rel[axis] = 0
        self.target[axis] = float(PHYSICAL[axis].clamp(value))

    def set_rel(self, axis: Axis, raw_speed: int) -> None:
        self._advance()
        self._record("rel", axis, int(raw_speed))
        self.target.pop(axis, None)
        self.rel[axis] = int(raw_speed)

    def set_rel_pantilt(self, pan_raw: int, tilt_raw: int) -> None:
        self._advance()
        self._record("rel_pt", int(pan_raw), int(tilt_raw))
        for ax, v in ((Axis.PAN, pan_raw), (Axis.TILT, tilt_raw)):
            self.target.pop(ax, None)
            self.rel[ax] = int(v)

    def get_auto(self, axis: Axis) -> Optional[bool]:
        return self.auto_focus if axis == Axis.FOCUS else None

    def set_auto(self, axis: Axis, on: bool) -> None:
        self._record("auto", axis, on)
        if axis == Axis.FOCUS:
            self.auto_focus = on

    def get_image(self, name: str):
        return (self.image[name], False) if name in self.image else None

    def set_image(self, name: str, value: int, auto: bool = False) -> None:
        self.image[name] = int(value)

    # test helpers
    def moving(self) -> dict:
        self._advance()
        return {ax: v for ax, v in self.rel.items() if v}
