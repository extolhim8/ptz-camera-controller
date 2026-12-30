"""Auto Track on a simulated PTZ Pro 2 (tools/track_sim.py): keeps up with people who walk and run,
stays calm, and always stops."""
import sys
import time
from pathlib import Path

import numpy as np
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
import track_sim as S  # noqa: E402

from ptzcontrol.camera.base import Axis  # noqa: E402
from ptzcontrol.config import CameraSettings, MotionSettings, TrackingSettings, VideoSettings  # noqa: E402
from ptzcontrol.motion.controller import MotionController  # noqa: E402
from ptzcontrol.tracking.engine import FrameReader, TrackingEngine  # noqa: E402
from ptzcontrol.tracking.framing import AutoFramer  # noqa: E402
from ptzcontrol.tracking.target import LockState  # noqa: E402

REAL = dict(fps=15, delay=0.25, noise=0.015, miss=0.05)


def _pans(r):
    return int(r["starts"].split("/")[0])


@pytest.mark.parametrize("who, furthest, starts", [
    ("walks 7 deg/s", 0.16, 5), ("jogs 12 deg/s", 0.25, 5), ("runs 19 deg/s", 0.46, 5), ("runs there and back", 0.44, 6)])
def test_follows_walkers_and_runners_in_a_few_smooth_moves(who, furthest, starts):
    r = S.run(who, **REAL)
    assert r["gone"] == 0 and r["max"] < furthest and r["end"] < 0.08, r
    assert _pans(r) <= starts, r                       # (it used to be ~30-40 short pulses)


def test_sprinter_who_leaves_the_picture_is_caught_again():
    r = S.run("sprints 28 deg/s", **REAL)
    assert 0 < r["gone"] < 1.5 and r["end"] < 0.1, r


def test_a_standing_person_does_not_make_the_camera_move():
    for zoom in (100, 250, 400):
        r = S.run("stands, sways", zoom=zoom, slower=0.5, **REAL)
        pan, tilt = (int(v) for v in r["starts"].split("/"))
        assert pan == 0 and tilt <= 4, (zoom, r)       # (one or two first steps to frame them)


def test_still_fine_when_the_camera_differs_from_what_we_measured(monkeypatch):
    for k, v in (("PAN_SLOW", 8.5), ("PAN_FAST", 17.0), ("LAG_S", 0.25)):
        monkeypatch.setattr(S.Ptz2Sim, k, v)
    r = S.run("runs there and back", **REAL)
    assert r["gone"] < 1.0 and r["end"] < 0.15 and _pans(r) <= 8, r


def test_chase_ends_by_itself():
    """Target ran out of the picture and never comes back: go on for chase_s, then rest."""
    f, t, pans = AutoFramer(TrackingSettings(chase_s=1.5)), 0.0, []
    for i in range(12):                                # walks out to the right
        x = 0.5 + 0.045 * i
        f.update((x - 0.04, 0.3, min(1.0, x + 0.04), 0.9), LockState.LOCKED, 0, 0.0, 0.066, t, False, one_speed=True)
        t += 0.066
    t0 = t
    while t < t0 + 4:
        c = f.update(None, LockState.LOST, t - t0, 0.0, 0.066, t, False, one_speed=True)
        pans.append((t - t0, c.pan))
        t += 0.066
    assert all(p > 0 for s, p in pans if s < 1.4) and all(p == 0 for s, p in pans if s > 1.6)


def test_person_lost_in_the_middle_is_not_chased():
    f, t = AutoFramer(TrackingSettings()), 0.0
    for _ in range(10):
        f.update((0.46, 0.3, 0.54, 0.9), LockState.LOCKED, 0, 0.0, 0.066, t, False, one_speed=True)
        t += 0.066
    assert f.update(None, LockState.LOST, 0.1, 0.0, 0.066, t, False, one_speed=True).pan == 0


def test_camera_stops_when_the_pictures_stop_coming():
    """OBS freezes in the middle of a run: the lease runs out and the camera stops (twice)."""
    clock = S.Clock()
    world = S.SimWorld(n_people=1)
    cam = S.Ptz2Sim(world, clock)
    ctrl = MotionController(CameraSettings(), MotionSettings(), lambda: cam, clock=clock, threaded=False)
    ctrl.tick()
    eng = TrackingEngine(ctrl, VideoSettings(fps=15), TrackingSettings(), source_factory=lambda v: None)

    class Eyes:
        box = (0.85, 0.3, 0.95, 0.9)

        def detect(self, _f):
            from ptzcontrol.tracking.detector import Detection
            return [Detection(self.box, 0.9)]
    eng._detector = Eyes()
    eng.set_tracking(True)
    for _ in range(12):
        eng.process(np.zeros((90, 160, 3), np.uint8), clock())
        for _ in range(2):
            clock.t += 1 / 30
            ctrl.tick()
    assert ctrl._rel_sent[Axis.PAN] == 1               # running after them
    cam.log.clear()
    for _ in range(45):                                # ... no more pictures
        clock.t += 1 / 30
        ctrl.tick()
    assert ctrl._rel_sent[Axis.PAN] == 0
    assert len([e for e in cam.log if e[1] == "rel" and e[2] == (Axis.PAN, 0)]) >= 2


class _Source:
    def __init__(self, fail_after=10 ** 9):
        self.n, self.fail_after = 0, fail_after

    def read(self):
        time.sleep(0.03)                               # like an OBS snapshot
        self.n += 1
        if self.n > self.fail_after:
            raise RuntimeError("OBS closed")
        return np.full((4, 4, 3), self.n % 250, np.uint8)


def test_pictures_are_fetched_while_the_last_one_is_analysed():
    rd = FrameReader(_Source(), fps=30)
    try:
        t0, n, seen = time.monotonic(), 0, []
        while time.monotonic() - t0 < 1.0:
            f = rd.next()
            seen.append(int(f[0, 0, 0]))
            time.sleep(0.03)                           # like finding the people
            n += 1
        assert n > 20                                  # one after the other would give ~16
        assert seen == sorted(set(seen))               # never the same picture twice
    finally:
        rd.stop()


def test_reader_passes_errors_on():
    rd = FrameReader(_Source(fail_after=3), fps=100)
    with pytest.raises(RuntimeError, match="OBS closed"):
        for _ in range(10):
            rd.next()
    rd.stop()
