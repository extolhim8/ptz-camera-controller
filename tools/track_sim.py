"""How well does Auto Track follow people who walk and run? A simulated PTZ Pro 2, no hardware.

    python tools/track_sim.py [--fps 12] [--delay 0.2]

The real tracking engine, framer and motion controller drive a camera with the measured habits of
the PTZ Pro 2 (docs/HARDWARE.md): one pan speed that is slow (~11 deg/s) for the first ~2 s of a move
and then ~20 deg/s, a start delay, pan and tilt on one shared control, and a picture that arrives late.
Per scenario: how far the person gets from the middle (0.5 = the edge of the picture), how long they
are out of the picture, and how often the camera starts to move (calmness).
"""
from __future__ import annotations

import argparse
import math
import random
import sys
from collections import deque
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from ptzcontrol.camera.base import Axis, Range  # noqa: E402
from ptzcontrol.camera.mock import MockCamera, SimWorld  # noqa: E402
from ptzcontrol.config import CameraSettings, MotionSettings, TrackingSettings, VideoSettings  # noqa: E402
from ptzcontrol.motion.controller import MotionController  # noqa: E402
from ptzcontrol.tracking.detector import Detection  # noqa: E402
from ptzcontrol.tracking.engine import TrackingEngine  # noqa: E402
from ptzcontrol.video.sim import SimSource  # noqa: E402


class Clock:
    t = 1000.0

    def __call__(self) -> float:
        return self.t


class Ptz2Sim(MockCamera):
    """PTZ Pro 2 habits: see the module docstring. Independent axes, as while a diagonal blends."""
    PAN_SLOW, PAN_FAST, RAMP_S, TILT = 10.7, 20.5, 2.0, 17.0
    LAG_S = 0.15            # the motors follow every command (start AND stop) this much later
    FORGET_S = 0.06         # a stop longer than this starts the slow phase again (0.1 s does: measured)

    def __init__(self, world, clock):
        super().__init__(world=world, clock=clock)
        self.caps.combined_pantilt = False
        for ax in (Axis.PAN, Axis.TILT):
            self.caps.relative[ax] = Range(1, 1, 1, 1)
            del self.caps.absolute[ax]
            self.caps.readable.discard(ax)
        del self.caps.relative[Axis.ZOOM]
        self.queue: deque = deque()                          # (when the motor obeys, axis, raw)
        self.motor = {Axis.PAN: 0, Axis.TILT: 0}
        self.since = {Axis.PAN: 0.0, Axis.TILT: 0.0}
        self.stopped = {Axis.PAN: -9.0, Axis.TILT: -9.0}
        self.starts = {Axis.PAN: 0, Axis.TILT: 0}

    set_rel_pantilt = MockCamera.__mro__[1].set_rel_pantilt

    def set_rel(self, axis, raw):
        self._record("rel", axis, int(raw))
        self.rel[axis] = int(raw) if axis not in self.motor else 0
        if axis in self.motor:
            self.queue.append((self.clock() + self.LAG_S, axis, int(raw)))

    def drive(self, now: float, dt: float) -> None:
        while self.queue and self.queue[0][0] <= now:
            t, ax, raw = self.queue.popleft()
            if raw and raw != self.motor[ax]:
                if self.motor[ax] or t - self.stopped[ax] > self.FORGET_S:
                    self.since[ax] = t
                self.starts[ax] += self.motor[ax] == 0
            elif not raw and self.motor[ax]:
                self.stopped[ax] = t
            self.motor[ax] = raw
        for ax, raw in self.motor.items():
            z = (self.pos[Axis.ZOOM] - 100) / 900            # the camera slows itself when zoomed in
            v = self.TILT if ax == Axis.TILT else \
                self.PAN_FAST if now - self.since[ax] > self.RAMP_S and z < 0.35 else self.PAN_SLOW
            self.pos[ax] += raw * v * (1 - 0.47 * z) * dt


class DelayedEyes:
    """Detector that sees what the camera saw ``delay`` seconds ago (video + OBS + detection time)."""
    backend = "delayed simulator"

    def __init__(self, world, src, clock, delay, noise=0.0, miss=0.0):
        self.world, self.src, self.clock, self.delay = world, src, clock, delay
        self.noise, self.miss = noise, miss                  # shaky boxes (of their size), missed people
        self.rng = random.Random(3)
        self.past: deque = deque()

    def look(self):
        img = self.src.read()
        self.past.append((self.clock(), img, [b for _p, b in self.world.ground_truth(640, 360)]))
        while len(self.past) > 1 and self.past[1][0] <= self.clock() - self.delay:
            self.past.popleft()
        return self.past[0][1]

    def detect(self, _frame):
        out = []
        for b in self.past[0][2]:
            if self.rng.random() >= self.miss:
                w, h = (b[2] - b[0]) * self.noise, (b[3] - b[1]) * self.noise
                out.append(Detection(tuple(min(1.0, max(0.0, v + self.rng.gauss(0, d)))
                                           for v, d in zip(b, (w, h, w, h))), 0.9))
        return out


# person's speed in deg/s over time; a 12 m wide stage seen from 12 m: 1.4 m/s walk ~ 7 deg/s,
# fast walk ~ 10, jogging 2.5 m/s ~ 12, running 4 m/s ~ 19
SCENARIOS = {
    "stands, sways": lambda t: 1.5 * math.cos(t * 1.3),
    "walks 7 deg/s": lambda t: 7.0 if 2 < t < 9 else 0.0,
    "walks to and fro": lambda t: 0.0 if t < 2 else (8.0 if int((t - 2) / 4) % 2 == 0 else -8.0),
    "jogs 12 deg/s": lambda t: 12.0 if 2 < t < 7 else 0.0,
    "runs 19 deg/s": lambda t: 19.0 if 2 < t < 6 else 0.0,
    "runs there and back": lambda t: 0.0 if t < 2 else 17.0 if t < 5 else -17.0 if t < 10 else 0.0,
    "sprints 28 deg/s": lambda t: 28.0 if 2 < t < 4.2 else 0.0,
}


def run(name: str, fps: float, delay: float, motion=None, tracking=None, seconds: float = 14.0,
        zoom: int = 100, noise: float = 0.0, miss: float = 0.0, slower: float = 1.0) -> dict:
    clock = Clock()
    world = SimWorld(n_people=3)
    world.HFOV_WIDE = 82.0
    world.paused = True
    world.people[0].az, world.people[2].az = -34.0, 36.0
    target = world.people[1]
    cam = Ptz2Sim(world, clock)
    cam.pos[Axis.ZOOM] = world.zoom = float(zoom)
    ctrl = MotionController(CameraSettings(), motion or MotionSettings(), lambda: cam, clock=clock, threaded=False)
    ctrl.tick()
    tr = tracking or TrackingSettings(headroom=0.4)
    eng = TrackingEngine(ctrl, VideoSettings(source="mock", fps=fps), tr, source_factory=lambda v: None,
                         detector_factory=lambda c, v: None)
    eyes = eng._detector = DelayedEyes(world, SimSource(640, world), clock, delay, noise, miss)
    eng.set_tracking(True)
    off, gone, wrong = [], 0.0, 0
    t0 = clock()
    next_frame = t0
    locked = False
    step = 1 / 120
    while clock() - t0 < seconds:
        t = clock() - t0
        target.az += SCENARIOS[name](t) * slower * step
        clock.t += step
        cam.drive(clock(), step)
        cam._advance()
        if clock() >= next_frame:
            next_frame += 1 / fps
            frame = eyes.look()
            snap = eng.process(frame, clock())
            if not locked and snap.tracks:
                eng.select_at(0.5, 0.5)
                locked = True
        ctrl.tick()
        x = (target.az - cam.pos[Axis.PAN]) / world.hfov()
        if t > 1.5:
            off.append(abs(x))
            gone += step if abs(x) > 0.5 else 0.0
    last = [v for v in off[-int(2 / step):]]
    return {"max": max(off), "rms": math.sqrt(sum(v * v for v in off) / len(off)), "gone": gone,
            "end": sum(last) / len(last), "starts": f"{cam.starts[Axis.PAN]}/{cam.starts[Axis.TILT]}"}


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--fps", type=float, default=12)
    ap.add_argument("--delay", type=float, default=0.25)
    ap.add_argument("--zoom", type=int, default=100)
    ap.add_argument("--noise", type=float, default=0.015, help="box jitter as a part of the person's size")
    ap.add_argument("--miss", type=float, default=0.05, help="share of pictures in which a person is missed")
    ap.add_argument("--slower", type=float, default=1.0, help="person's speed factor (zoomed in: e.g. 0.3)")
    args = ap.parse_args()
    print(f"{args.fps:.0f} pictures/s, {args.delay:.2f} s late, zoom {args.zoom}, box noise {args.noise:.0%}, "
          f"missed {args.miss:.0%}, person x{args.slower}")
    print(f"{'':22} {'furthest off':>12} {'average off':>11} {'out of picture':>14} {'off at the end':>14} {'pan/tilt runs':>13}")
    for name in SCENARIOS:
        r = run(name, args.fps, args.delay, zoom=args.zoom, noise=args.noise, miss=args.miss, slower=args.slower)
        print(f"{name:22} {r['max']:12.2f} {r['rms']:11.2f} {r['gone']:12.1f} s {r['end']:14.2f} {r['starts']:>11}")
    print("off = distance from the middle of the picture; 0.50 = at its edge")
    return 0


if __name__ == "__main__":
    sys.exit(main())
