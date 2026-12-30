"""Tracking stack tests: tracker IDs, target lock vs. crowds, framing, and a closed-loop
simulation (simulated camera + simulated stage) proving the camera follows the target."""
import numpy as np
from conftest import FakeClock

from ptzcontrol.camera.base import Axis
from ptzcontrol.camera.mock import MockCamera, SimWorld
from ptzcontrol.config import CameraSettings, MotionSettings, TrackingSettings, VideoSettings
from ptzcontrol.motion.controller import MotionController
from ptzcontrol.tracking import appearance
from ptzcontrol.tracking.engine import TrackingEngine
from ptzcontrol.tracking.framing import AutoFramer
from ptzcontrol.tracking.target import LockState, TargetLock
from ptzcontrol.tracking.tracker import MultiTracker
from ptzcontrol.video.sim import SimDetector, SimSource


def colour_feat(bgr):
    img = np.zeros((100, 40, 3), np.uint8)
    img[:] = bgr
    return appearance.describe(img, (0, 0, 1, 1))


RED, BLUE, GREEN = colour_feat((30, 30, 200)), colour_feat((200, 60, 30)), colour_feat((40, 180, 40))


def test_appearance_distance_separates_colours():
    assert appearance.distance(RED, RED) < 0.05
    assert appearance.distance(RED, BLUE) > 0.8


def test_tracker_keeps_ids_when_people_cross():
    tr = MultiTracker(min_hits=1)
    t = 0.0
    ids = {}
    for i in range(30):                      # red walks right, blue walks left, they cross
        xr, xb = 0.1 + i * 0.025, 0.8 - i * 0.025
        boxes = [(xr, 0.3, xr + 0.1, 0.9), (xb, 0.32, xb + 0.1, 0.9)]
        tracks = tr.update(boxes, [RED, BLUE], t)
        t += 0.1
        for trk in tracks:
            if trk.visible():
                key = "red" if appearance.distance(trk.feat, RED) < 0.3 else "blue"
                ids.setdefault(key, set()).add(trk.id)
    assert len(ids["red"]) == 1 and len(ids["blue"]) == 1


def _tracks(tr, t, people):
    return tr.update([p[0] for p in people], [p[1] for p in people], t)


def test_lock_is_not_stolen_by_new_people():
    cfg = TrackingSettings()
    tr, lock = MultiTracker(min_hits=1), TargetLock(cfg)
    tracks = _tracks(tr, 0.0, [((0.4, 0.2, 0.55, 0.9), RED)])
    lock.update(tracks, 0.0, auto_pick=True, min_hits=1)
    target = lock.target_id
    t = 0.1
    for i in range(20):                      # a bigger, more central crowd walks in
        crowd = [((0.45 + 0.02 * k, 0.1, 0.65 + 0.02 * k, 1.0), c) for k, c in enumerate((BLUE, GREEN, BLUE))]
        tracks = _tracks(tr, t, [((0.2, 0.2, 0.35, 0.9), RED)] + crowd)
        got = lock.update(tracks, t, auto_pick=True, min_hits=1)
        t += 0.1
        assert got is not None and got.id == target


def test_lost_target_is_reacquired_by_appearance_not_by_others():
    cfg = TrackingSettings(reacquire_s=5)
    tr, lock = MultiTracker(min_hits=1, max_age_s=0.3), TargetLock(cfg)
    tracks = _tracks(tr, 0.0, [((0.4, 0.2, 0.55, 0.9), RED), ((0.7, 0.2, 0.85, 0.9), BLUE)])
    lock.update(tracks, 0.0, auto_pick=False, min_hits=1)
    lock.select_at(0.47, 0.5, tracks)
    assert lock.state == LockState.LOCKED
    t = 0.1
    for _ in range(10):                      # red disappears (behind the pulpit); blue stays
        tracks = _tracks(tr, t, [((0.7, 0.2, 0.85, 0.9), BLUE)])
        got = lock.update(tracks, t, auto_pick=True, min_hits=1)
        t += 0.1
    assert got is None and lock.state == LockState.LOST
    for _ in range(3):                       # red re-appears elsewhere -> new track id
        tracks = _tracks(tr, t, [((0.2, 0.2, 0.35, 0.9), RED), ((0.7, 0.2, 0.85, 0.9), BLUE)])
        got = lock.update(tracks, t, auto_pick=True, min_hits=1)
        t += 0.1
    assert got is not None and appearance.distance(got.feat, RED) < 0.2
    assert lock.state == LockState.LOCKED


def test_cycle_and_click_select():
    tr, lock = MultiTracker(min_hits=1), TargetLock(TrackingSettings())
    tracks = _tracks(tr, 0.0, [((0.1, 0.2, 0.2, 0.9), RED), ((0.5, 0.2, 0.6, 0.9), BLUE),
                               ((0.8, 0.2, 0.9, 0.9), GREEN)])
    assert lock.select_at(0.55, 0.5, tracks)
    blue = lock.target_id
    lock.cycle(tracks, +1)
    assert lock.target_id != blue
    lock.cycle(tracks, -1)
    assert lock.target_id == blue


def test_framer_deadzone_and_direction():
    f = AutoFramer(TrackingSettings(accel=100))
    c = f.update((0.47, 0.25, 0.55, 0.95), LockState.LOCKED, 0, 0.0, 0.1, 0.0, False)
    assert c.pan == 0 and c.tilt == 0                     # inside dead zone
    c = f.update((0.8, 0.25, 0.9, 0.95), LockState.LOCKED, 0, 0.0, 0.1, 0.1, False)
    assert c.pan > 0                                      # target right -> pan right
    c = f.update((0.45, 0.6, 0.55, 1.0), LockState.LOCKED, 0, 0.0, 0.1, 0.2, False)
    assert c.tilt < 0                                     # target low -> tilt down


def test_closed_loop_simulation_follows_target():
    """Simulated camera + stage + tracker: the camera must centre on the person it locked,
    and keep following them while they walk, ignoring the others."""
    clock = FakeClock()
    world = SimWorld(n_people=3)
    world.paused = True                       # we move people manually below
    cam = MockCamera(world=world, clock=clock)
    ctrl = MotionController(CameraSettings(), MotionSettings(), lambda: cam, clock=clock, threaded=False)
    ctrl.tick()
    video = VideoSettings(source="mock", fps=12)
    eng = TrackingEngine(ctrl, video, TrackingSettings(), source_factory=lambda v: None,
                         detector_factory=lambda c, v: SimDetector(world))
    eng._detector = SimDetector(world)
    src = SimSource(640, world)
    eng.set_tracking(True)

    # person 2 stands at az=0 (centre); lock them explicitly
    frame = src.read()
    eng.process(frame, clock())
    eng.process(src.read(), clock() + 0.01)
    eng.select_at(0.5, 0.5)
    target = world.people[1]
    for step in range(12 * 20):               # 20 simulated seconds at 12 fps
        if step > 12 * 4:                     # after 4 s the target walks to the right
            target.az = min(40.0, target.az + 0.12)
        eng.process(src.read(), clock())
        for _ in range(3):                    # ~1/12 s of controller ticks
            clock.advance(1 / 36)
            ctrl.tick()
    assert eng.lock.state == LockState.LOCKED
    tid = eng.lock.target_id
    gt = dict(world.ground_truth(640, 360))
    assert target.pid in gt
    x1, _, x2, _ = gt[target.pid]
    assert abs((x1 + x2) / 2 - 0.5) < 0.2, "camera did not keep the target near centre"
    assert abs(cam.pos[Axis.PAN] - target.az) < 8
    assert tid is not None
