"""MotionController safety tests: a held move must stop on release, on watchdog
expiry, and on panic stop - the bug that made us write this app."""
from conftest import FakeClock

from ptzcontrol.camera.base import Axis
from ptzcontrol.camera.mock import MockCamera, SimWorld
from ptzcontrol.config import CameraSettings, MotionSettings
from ptzcontrol.motion.controller import MotionController


def make(cam_cfg=None, mcfg=None):
    clock = FakeClock()
    cam = MockCamera(world=SimWorld(), clock=clock)
    ctrl = MotionController(cam_cfg or CameraSettings(), mcfg or MotionSettings(), lambda: cam,
                            clock=clock, threaded=False)
    ctrl.tick()   # connect (sends safety STOPs)
    assert ctrl.state.connected
    for _ in range(6):                  # let the repeat-STOP go out before tests inspect the log
        clock.advance(1 / 30)
        ctrl.tick()
    cam.log.clear()
    return ctrl, cam, clock


def run(ctrl, clock, seconds, step=1 / 30):
    """Tick like the real worker: every `step`, and exactly at the controller's next deadline
    (click steps, repeat-STOPs, diagonal switches). Input wakes the real worker at once, so
    the first tick is now."""
    end = clock() + seconds
    ctrl.tick()
    while clock() < end - 1e-9:
        nxt = min(end, clock() + step)
        dl = ctrl._next_deadline(clock())
        if dl is not None and dl < nxt:
            nxt = dl + 0.0005
        clock.advance(max(1e-6, nxt - clock()))
        ctrl.tick()


def test_press_and_release_stops_immediately():
    ctrl, cam, clock = make()
    ctrl.move(pan=-1.0)
    run(ctrl, clock, 0.3)               # held (within the 400 ms watchdog window)
    assert cam.moving().get(Axis.PAN, 0) < 0
    ctrl.release(Axis.PAN)
    ctrl.release(Axis.TILT)
    ctrl.tick()                         # the very next tick sends STOP
    assert Axis.PAN not in cam.moving()
    stops = [e for e in cam.log if e[1] == "rel_pt" and e[2] == (0, 0)]
    assert stops, "stop command was not sent"


def test_double_stop_is_sent():
    ctrl, cam, clock = make()
    ctrl.move(pan=1.0)
    run(ctrl, clock, 0.3)
    ctrl.stop()
    run(ctrl, clock, 0.2)
    stops = [e for e in cam.log if e[1] == "rel_pt" and e[2] == (0, 0)]
    assert len(stops) >= 2


def test_watchdog_stops_unrefreshed_move():
    ctrl, cam, clock = make()
    ctrl.move(pan=1.0)                  # pressed... and the mouse-up never arrives
    run(ctrl, clock, 0.2)
    assert cam.moving()
    run(ctrl, clock, 0.5)               # hold_timeout_ms = 400 -> must be stopped
    assert not cam.moving()


def test_heartbeat_keeps_move_alive():
    ctrl, cam, clock = make()
    for _ in range(20):                 # 2 seconds of holding with 100 ms heartbeats
        ctrl.move(pan=1.0)
        run(ctrl, clock, 0.1)
    assert cam.moving().get(Axis.PAN, 0) > 0


def test_quick_tap_nudges_for_min_move():
    ctrl, cam, clock = make(mcfg=MotionSettings(min_move_ms=100))
    start = cam.get_abs(Axis.PAN)
    ctrl.move(pan=1.0)
    ctrl.tick()
    ctrl.release(Axis.PAN)              # released after ~0 ms
    ctrl.tick()
    assert cam.moving().get(Axis.PAN, 0) > 0   # still nudging
    run(ctrl, clock, 0.2)
    assert not cam.moving()
    assert cam.get_abs(Axis.PAN) >= start


def test_panic_stop_resends_even_if_believed_stopped():
    ctrl, cam, clock = make()
    cam.set_rel(Axis.PAN, 10)           # something else (IR remote / old app) started a move
    ctrl.stop_all()
    ctrl.tick()
    assert not cam.moving()


def test_manual_overrides_tracker():
    ctrl, cam, clock = make()
    ctrl.set_velocity(Axis.PAN, 0.5, source="tracker", ttl=1.0)
    ctrl.set_velocity(Axis.PAN, -1.0, source="ui")
    ctrl.tick()
    assert cam.moving()[Axis.PAN] < 0
    ctrl.release(Axis.PAN)
    run(ctrl, clock, 0.3)
    # tracker is suppressed for manual_override_s after manual input
    ctrl.set_velocity(Axis.PAN, 0.5, source="tracker", ttl=1.0)
    ctrl.tick()
    assert Axis.PAN not in cam.moving()
    clock.advance(2.5)
    ctrl.set_velocity(Axis.PAN, 0.5, source="tracker", ttl=1.0)
    ctrl.tick()
    assert cam.moving()[Axis.PAN] > 0


def test_speed_slider_scales_manual_speed():
    slow, cam_s, clock_s = make(mcfg=MotionSettings(speed=10, precision_zoom_scaling=False))
    fast, cam_f, clock_f = make(mcfg=MotionSettings(speed=100, precision_zoom_scaling=False))
    slow.move(pan=1.0)
    fast.move(pan=1.0)
    slow.tick()
    fast.tick()
    assert 0 < cam_s.moving()[Axis.PAN] < cam_f.moving()[Axis.PAN]


def test_absolute_stepping_mode_is_bounded():
    ctrl, cam, clock = make(cam_cfg=CameraSettings(pan_tilt_mode="absolute"),
                            mcfg=MotionSettings(pan_max=20, speed=100))
    assert ctrl.state.modes[Axis.PAN] == "absolute"
    for _ in range(60):
        ctrl.move(pan=1.0)
        run(ctrl, clock, 0.1)
    assert all(e[1] == "abs" for e in cam.log)
    assert max(e[2][1] for e in cam.log if e[2][0] == Axis.PAN) <= 20
    ctrl.release(Axis.PAN)
    n = len(cam.log)
    run(ctrl, clock, 0.5)
    assert len(cam.log) == n            # nothing more is sent after release


def test_goto_and_capture_presets():
    ctrl, cam, clock = make()
    fut = ctrl.goto({"pan": 30, "tilt": 10, "zoom": 400}, duration=0.0)
    ctrl.tick()
    assert fut.result(timeout=1)
    run(ctrl, clock, 1.0)               # let the simulated motor arrive
    cap = ctrl.capture_position()
    ctrl.tick()
    pos = cap.result(timeout=1)
    assert pos["pan"] == 30 and pos["tilt"] == 10 and pos["zoom"] == 400


def test_smooth_goto_is_cancelled_by_manual_input():
    ctrl, cam, clock = make()
    fut = ctrl.goto({"pan": 100}, duration=3.0)
    run(ctrl, clock, 0.5)
    ctrl.move(pan=-1.0)
    ctrl.tick()
    assert fut.result(timeout=1) is False


def test_reconnects_after_usb_error():
    ctrl, cam, clock = make()
    cam.fail_next = 1
    ctrl.move(pan=1.0)
    ctrl.tick()                         # error -> disconnected
    assert not ctrl.state.connected
    clock.advance(1.0)
    ctrl.tick()                         # reconnects and sends stops
    assert ctrl.state.connected


def test_soft_limits_stop_relative_moves():
    ctrl, cam, clock = make(mcfg=MotionSettings(pan_max=10, speed=100))
    for _ in range(40):
        ctrl.move(pan=1.0)
        run(ctrl, clock, 0.1)
    assert cam.get_abs(Axis.PAN) <= 14   # stops at the limit (plus one tick of travel)
    assert not cam.moving()


class SingleSpeedCam(MockCamera):
    """Like the PTZ Pro 2: relative pan/tilt with ONE speed, no position read-back."""

    def __init__(self, clock):
        super().__init__(world=SimWorld(), clock=clock)
        from ptzcontrol.camera.base import Range
        self.caps.relative[Axis.PAN] = Range(1, 1, 1, 1)
        self.caps.relative[Axis.TILT] = Range(1, 1, 1, 1)
        self.caps.combined_pantilt = False
        del self.caps.absolute[Axis.PAN]
        del self.caps.absolute[Axis.TILT]
        self.caps.readable.discard(Axis.PAN)
        self.caps.readable.discard(Axis.TILT)

    def set_rel(self, axis, raw_speed):
        # Pan and tilt share ONE control: any pan/tilt command also zeroes the other axis
        # (the strict version of what usbvideo does on the real camera).
        super().set_rel(axis, raw_speed)
        other = {Axis.PAN: Axis.TILT, Axis.TILT: Axis.PAN}.get(axis)
        if other is not None:
            self.rel[other] = 0

    set_rel_pantilt = MockCamera.__mro__[1].set_rel_pantilt   # base: separate calls, stop-first


def make_single(mcfg=None):
    clock = FakeClock()
    cam = SingleSpeedCam(clock)
    ctrl = MotionController(CameraSettings(), mcfg or MotionSettings(), lambda: cam, clock=clock, threaded=False)
    ctrl.tick()
    for _ in range(6):
        clock.advance(1 / 30)
        ctrl.tick()
    cam.log.clear()
    return ctrl, cam, clock


def test_single_speed_full_speed_is_continuous():
    ctrl, cam, clock = make_single(MotionSettings(speed=100))
    for _ in range(10):
        ctrl.move(pan=1.0)
        run(ctrl, clock, 0.1)
    starts = [e for e in cam.log if e[2] == (Axis.PAN, 1)]
    stops = [e for e in cam.log if e[2] == (Axis.PAN, 0)]
    assert len(starts) == 1 and not stops        # one start, no pulsing


def test_single_speed_manual_is_smooth_even_at_low_slider():
    ctrl, cam, clock = make_single(MotionSettings(speed=5))
    for _ in range(10):
        ctrl.move(pan=1.0)
        run(ctrl, clock, 0.1)
    assert len([e for e in cam.log if e[2] == (Axis.PAN, 1)]) == 1     # one start, no pulsing
    assert not [e for e in cam.log if e[2] == (Axis.PAN, 0)]


def test_single_speed_tap_step_follows_slider():
    small, cam_s, clk_s = make_single(MotionSettings(speed=1))
    big, cam_b, clk_b = make_single(MotionSettings(speed=100))
    for ctrl, clk in ((small, clk_s), (big, clk_b)):
        ctrl.move(pan=1.0)
        ctrl.tick()
        ctrl.release(Axis.PAN)
        ctrl.release(Axis.TILT)
        run(ctrl, clk, 1.0)

    def moved(cam):
        on = [e[0] for e in cam.log if e[2] == (Axis.PAN, 1)]
        off = [e[0] for e in cam.log if e[2] == (Axis.PAN, 0)]
        return off[0] - on[0]
    assert moved(cam_s) < 0.1 < 0.4 < moved(cam_b)


def test_single_speed_manual_pulsing_when_enabled():
    ctrl, cam, clock = make_single(MotionSettings(speed=20, manual_pulse_below=0.5, precision_zoom_scaling=False))
    for _ in range(10):                          # 1 s of holding at 20 % -> pulses
        ctrl.move(pan=1.0)
        run(ctrl, clock, 0.1)
    starts = [e for e in cam.log if e[2] == (Axis.PAN, 1)]
    stops = [e for e in cam.log if e[2] == (Axis.PAN, 0)]
    assert len(starts) >= 3 and len(stops) >= 2  # ~4 pulses per second
    ctrl.release(Axis.PAN)
    ctrl.release(Axis.TILT)
    run(ctrl, clock, 0.3)
    assert not cam.moving()


def test_zoom_glide_one_command_then_predicted_stop():
    """Absolute-only zoom: hold = one native move to the end, release = stop where the lens is."""
    clock = FakeClock()
    cam = SingleSpeedCam(clock)
    del cam.caps.relative[Axis.ZOOM]
    mcfg = MotionSettings(zoom_full_s=4.5, zoom_latency_s=0.0)
    ctrl = MotionController(CameraSettings(), mcfg, lambda: cam, clock=clock, threaded=False)
    ctrl.tick()
    run(ctrl, clock, 0.3)
    cam.log.clear()
    for _ in range(10):                          # hold zoom-in for 1 s
        ctrl.set_velocity(Axis.ZOOM, 1.0, "ui")
        run(ctrl, clock, 0.1)
    zooms = [e[2][1] for e in cam.log if e[1] == "abs" and e[2][0] == Axis.ZOOM]
    assert zooms == [1000]                       # exactly one command while held
    ctrl.release(Axis.ZOOM)
    run(ctrl, clock, 0.2)
    zooms = [e[2][1] for e in cam.log if e[1] == "abs" and e[2][0] == Axis.ZOOM]
    assert len(zooms) == 2 and 260 < zooms[1] < 340  # ~1 s of a 4.5 s range = ~300


# ---------------------------------------------------------------- diagonals on shared pan/tilt
def _hold(ctrl, clock, seconds, **v):
    t = 0.0
    while t < seconds:
        ctrl.move(**v)
        run(ctrl, clock, 0.1)
        t += 0.1


def _release_all(ctrl, clock):
    ctrl.release(Axis.PAN)
    ctrl.release(Axis.TILT)
    run(ctrl, clock, 0.5)


def test_diagonal_smooth_moves_both_axes():
    ctrl, cam, clock = make_single(MotionSettings(speed=100, diagonal_mode="smooth"))
    p0, t0 = cam.pos[Axis.PAN], cam.pos[Axis.TILT]
    _hold(ctrl, clock, 2.0, pan=1.0, tilt=1.0)
    dp, dt = cam.pos[Axis.PAN] - p0, cam.pos[Axis.TILT] - t0
    assert dp > 0.6 and dt > 0.6                      # both moved
    assert 0.5 < dp / dt < 2.0                        # ~45 degrees
    _release_all(ctrl, clock)
    assert not cam.moving()


def test_diagonal_smooth_never_stops_between_slices():
    """The PTZ Pro 2 only blends pan+tilt into one smooth diagonal when the START commands
    alternate with NO stop in between (a stop brakes both motors = the old 'ladder')."""
    ctrl, cam, clock = make_single(MotionSettings(speed=100, diagonal_mode="smooth", diagonal_cycle_ms=80))
    _hold(ctrl, clock, 1.0, pan=1.0, tilt=-1.0)
    rel = [e[2] for e in cam.log if e[1] == "rel"]
    assert (Axis.PAN, 1) in rel and (Axis.TILT, -1) in rel
    assert not [r for r in rel if r[1] == 0], f"a STOP was sent mid-diagonal: {rel}"
    assert len(rel) >= 10                             # ~25 alternating commands in 1 s at 80 ms
    _release_all(ctrl, clock)
    stops = [e[2] for e in cam.log if e[1] == "rel" and e[2][1] == 0]
    assert (Axis.PAN, 0) in stops and (Axis.TILT, 0) in stops   # release stops BOTH axes
    assert len(stops) >= 4                                       # ... twice (double stop)
    assert not cam.moving()


def test_diagonal_smooth_shallow_push_moves_one_axis():
    ctrl, cam, clock = make_single(MotionSettings(speed=100, diagonal_mode="smooth"))
    t0 = cam.pos[Axis.TILT]
    _hold(ctrl, clock, 1.5, pan=1.0, tilt=0.2)        # 11 degrees: closer to pan -> pan only
    assert abs(cam.pos[Axis.TILT] - t0) < 1e-6
    _release_all(ctrl, clock)


def test_diagonal_restarts_after_stop():
    """After a STOP mid-diagonal the next diagonal must command both axes again."""
    ctrl, cam, clock = make_single(MotionSettings(speed=100, diagonal_mode="smooth"))
    _hold(ctrl, clock, 0.5, pan=1.0, tilt=1.0)
    ctrl.stop_all()
    run(ctrl, clock, 0.3)
    assert not cam.moving()
    ctrl.release(source="ui")
    cam.log.clear()
    _hold(ctrl, clock, 0.5, pan=1.0, tilt=1.0)
    rel = [e[2] for e in cam.log if e[1] == "rel"]
    assert (Axis.PAN, 1) in rel and (Axis.TILT, 1) in rel
    _release_all(ctrl, clock)


def test_diagonal_dominant_mode_moves_one_axis():
    ctrl, cam, clock = make_single(MotionSettings(speed=100, diagonal_mode="dominant"))
    p0, t0 = cam.pos[Axis.PAN], cam.pos[Axis.TILT]
    _hold(ctrl, clock, 1.5, pan=-0.6, tilt=1.0)
    assert abs(cam.pos[Axis.PAN] - p0) < 1e-6 and cam.pos[Axis.TILT] - t0 > 1.0
    _release_all(ctrl, clock)


def test_switching_axis_is_not_killed_by_restop():
    """Release tilt and press pan in the same instant: the delayed second STOP for tilt must not
    halt the new pan move (on a shared control any STOP stops both axes)."""
    ctrl, cam, clock = make_single(MotionSettings(speed=100))
    _hold(ctrl, clock, 0.6, tilt=1.0)
    ctrl.release(Axis.TILT)
    p0 = cam.pos[Axis.PAN]
    _hold(ctrl, clock, 1.0, pan=1.0)
    assert cam.rel[Axis.PAN] == 1 and cam.pos[Axis.PAN] - p0 > 1.5
    _release_all(ctrl, clock)
    assert not cam.moving()


def test_settings_dialog_fields_exist_in_config():
    import dataclasses
    from ptzcontrol.config import AppConfig
    from ptzcontrol.ui.settings_dialog import FIELDS
    cfg = AppConfig()
    for page, fields in FIELDS.items():
        for section, name, _opts in fields:
            names = {f.name for f in dataclasses.fields(getattr(cfg, section))}
            assert name in names, f"Settings '{page}': {section}.{name} is not in config.py"


# ---------------------------------------------------------------- presets stored in the camera
class PresetCam(SingleSpeedCam):
    """PTZ Pro 2-like: absolute-only zoom that reads back its TARGET, 8 presets in the camera."""

    def __init__(self, clock):
        super().__init__(clock)
        del self.caps.relative[Axis.ZOOM]
        self.caps.hw_presets = 8
        self.slots: dict = {}
        self.zoom_target = self.pos[Axis.ZOOM]

    def set_abs(self, axis, value):
        super().set_abs(axis, value)
        if axis == Axis.ZOOM:
            self.zoom_target = float(value)

    def get_abs(self, axis):
        self._advance()
        return int(self.zoom_target) if axis == Axis.ZOOM else super().get_abs(axis)

    def hw_preset_save(self, slot):
        self._advance()
        self._record("hw_save", slot)
        self.slots[slot] = dict(self.pos)

    def hw_preset_recall(self, slot):
        self._advance()
        self._record("hw_recall", slot)
        for ax in (Axis.PAN, Axis.TILT, Axis.ZOOM):
            self.rel[ax] = 0
            self.target[ax] = self.slots[slot][ax]
        self.zoom_target = self.slots[slot][Axis.ZOOM]


def _wait(ctrl, clock, fut, limit=2.0):
    t = 0.0
    while not fut.done() and t < limit:
        run(ctrl, clock, 0.05)
        t += 0.05
    return fut.result()


def test_camera_preset_recall_returns_and_resyncs_zoom():
    clock = FakeClock()
    cam = PresetCam(clock)
    ctrl = MotionController(CameraSettings(), MotionSettings(speed=100, zoom_latency_s=0.0), lambda: cam,
                            clock=clock, threaded=False)
    ctrl.tick()
    run(ctrl, clock, 0.3)
    _hold(ctrl, clock, 1.0, pan=1.0)
    _release_all(ctrl, clock)
    _wait(ctrl, clock, ctrl.set_absolute(Axis.ZOOM, 500))
    run(ctrl, clock, 8.0)
    saved_pan = cam.pos[Axis.PAN]
    assert _wait(ctrl, clock, ctrl.hw_preset("save", 3)) is True
    _hold(ctrl, clock, 1.5, pan=-1.0)                 # move away ...
    _wait(ctrl, clock, ctrl.set_absolute(Axis.ZOOM, 100))
    run(ctrl, clock, 8.0)
    ctrl.move(tilt=1.0)                               # ... and the operator is still holding tilt
    run(ctrl, clock, 0.1)
    cam.log.clear()
    assert _wait(ctrl, clock, ctrl.hw_preset("recall", 3)) is True
    t_recall = next(e[0] for e in cam.log if e[1] == "hw_recall")
    late = [e for e in cam.log if e[1] == "rel" and e[0] > t_recall]
    assert not late, f"a STOP after the recall would abort the camera's move: {late}"
    run(ctrl, clock, 11.0)
    assert abs(cam.pos[Axis.PAN] - saved_pan) < 0.01
    assert abs(ctrl._zoom_model.pos - 500) < 1        # model follows the camera's own zoom move
    _hold(ctrl, clock, 0.5, pan=1.0)                  # manual control works afterwards
    assert cam.rel[Axis.PAN] == 1
    _release_all(ctrl, clock)


def test_camera_without_presets_raises():
    ctrl, cam, clock = make_single()
    fut = ctrl.hw_preset("recall", 1)
    run(ctrl, clock, 0.2)
    assert fut.exception() is not None


# ---------------------------------------------------------------- PTZ Pro 2 "sticky" wide zoom zone
class StickyZoomCam(SingleSpeedCam):
    """Below STICKY a moving lens ignores new targets until it leaves the zone or stops
    (then it goes to the latest one) - measured on the PTZ Pro 2, 2026-11-28."""
    STICKY = 475

    def __init__(self, clock):
        super().__init__(clock)
        del self.caps.relative[Axis.ZOOM]
        self.abs_zoom_rate = 100.0                 # 9 s for the whole range, like the real lens
        self.pending = None
        self.max_seen = self.pos[Axis.ZOOM]
        self.min_after = None

    def _advance(self):
        super()._advance()
        z = self.pos[Axis.ZOOM]
        if self.pending is not None and (z >= self.STICKY or Axis.ZOOM not in self.target):
            v, self.pending = self.pending, None
            self.target[Axis.ZOOM] = float(v)

    def set_abs(self, axis, value):
        if axis == Axis.ZOOM and Axis.ZOOM in self.target and self.pos[Axis.ZOOM] < self.STICKY:
            self._advance()
            self._record("abs", axis, int(value))
            self.pending = int(value)              # ignored for now
            return
        super().set_abs(axis, value)


# one hop + the moment in which the queued hop may already have started
MAX_OVERSHOOT_S = MotionSettings().zoom_hop_s + 0.13


def make_sticky():
    clock = FakeClock()
    cam = StickyZoomCam(clock)
    from ptzcontrol.camera.mock import ZOOM_RANGE
    rate = cam.abs_zoom_rate
    full = (ZOOM_RANGE.max - ZOOM_RANGE.min) / rate
    cam.motion_hints = {"zoom_sticky_below": StickyZoomCam.STICKY}
    ctrl = MotionController(CameraSettings(), MotionSettings(zoom_full_s=full, zoom_latency_s=0.0),
                            lambda: cam, clock=clock, threaded=False)
    ctrl.tick()
    run(ctrl, clock, 0.3)
    return ctrl, cam, clock, rate


def _zoom_trace(ctrl, cam, clock, seconds, v=0.0):
    zs = []
    t = 0.0
    while t < seconds:
        if v:
            ctrl.set_velocity(Axis.ZOOM, v, "ui")
        run(ctrl, clock, 1 / 30)
        cam._advance()                             # the simulated lens only moves when asked
        zs.append(cam.pos[Axis.ZOOM])
        t += 1 / 30
    return zs


def test_sticky_zone_zoom_in_release_overshoots_one_hop_at_most():
    ctrl, cam, clock, rate = make_sticky()
    _wait(ctrl, clock, ctrl.set_absolute(Axis.ZOOM, 100))
    run(ctrl, clock, 20.0)
    _zoom_trace(ctrl, cam, clock, 1.2, v=1.0)
    at_release = cam.pos[Axis.ZOOM]
    ctrl.release(Axis.ZOOM)
    after = _zoom_trace(ctrl, cam, clock, 4.0)
    assert at_release > 100                                     # it zoomed while held
    assert after[-1] - at_release <= MAX_OVERSHOOT_S * rate     # the running hop, nothing after it
    assert max(after) <= after[-1] + 0.5                        # never past the stop and back
    assert after[-1] < StickyZoomCam.STICKY


def test_sticky_zone_long_hold_crosses_into_a_glide():
    ctrl, cam, clock, rate = make_sticky()
    _wait(ctrl, clock, ctrl.set_absolute(Axis.ZOOM, 100))
    run(ctrl, clock, 20.0)
    cam.log.clear()
    zs = _zoom_trace(ctrl, cam, clock, (StickyZoomCam.STICKY - 100) / rate + 3.0, v=1.0)
    assert zs[-1] > StickyZoomCam.STICKY + 0.5 * rate           # kept going above the zone
    sent = [e[2][1] for e in cam.log if e[1] == "abs"]
    assert sent[-1] == 1000 and len(sent) >= 3                  # hops, then one glide command
    ctrl.release(Axis.ZOOM)
    z_rel = cam.pos[Axis.ZOOM]
    after = _zoom_trace(ctrl, cam, clock, 2.0)
    assert abs(after[-1] - z_rel) < 0.3 * rate                  # predicted stop above the zone


def test_sticky_zone_zoom_out_stops_near_release():
    ctrl, cam, clock, rate = make_sticky()
    _wait(ctrl, clock, ctrl.set_absolute(Axis.ZOOM, 1000))
    run(ctrl, clock, 20.0)
    zs = _zoom_trace(ctrl, cam, clock, (1000 - StickyZoomCam.STICKY) / rate + 1.2, v=-1.0)
    at_release = cam.pos[Axis.ZOOM]
    assert at_release < StickyZoomCam.STICKY                    # got into the zone
    ctrl.release(Axis.ZOOM)
    after = _zoom_trace(ctrl, cam, clock, 4.0)
    assert at_release - after[-1] <= MAX_OVERSHOOT_S * rate
    assert min(after) >= after[-1] - 0.5                        # never past the stop and back
    assert after[-1] > 150                                       # did NOT run to the wide end


def test_config_migration_v1_to_v4(tmp_path):
    import json
    from ptzcontrol.config import load_config
    p = tmp_path / "config.json"
    p.write_text(json.dumps({"version": 1, "motion": {"diagonal_mode": "share", "zoom_hop_gap_s": 0.1, "speed": 7,
                                                      "diagonal_cycle_ms": 300, "step_min_ms": 40},
                             "video": {"source": "none"},
                             "startup": {"auto_track": True, "recall_preset": 2, "start_minimized": True}}))
    cfg = load_config(p)
    assert cfg.motion.diagonal_mode == "smooth" and cfg.motion.diagonal_cycle_ms == 40
    assert cfg.motion.step_min_ms == 90 and cfg.motion.zoom_hop_s == 0.4
    assert cfg.motion.speed == 7 and cfg.video.source == "obs" and cfg.version == 5
    assert cfg.startup.start_minimized is True
    assert not hasattr(cfg.startup, "auto_track") and not hasattr(cfg.startup, "recall_preset")


# ---------------------------------------------------------------- click = one step, hold = move
def _press(ctrl, clock, seconds, source="ui", **v):
    """A button held for `seconds` with 100 ms heartbeats, then released."""
    t = 0.0
    while t < seconds:
        ctrl.move(**v, source=source, tap=True)
        step = min(0.1, seconds - t)
        run(ctrl, clock, step, step=min(1 / 30, step))
        t += step
    ctrl.release(Axis.PAN, source)
    ctrl.release(Axis.TILT, source)


def _moved_s(cam, axis):
    """Total seconds the axis was commanded to move (from the command log)."""
    total, on = 0.0, None
    for t, kind, arg in cam.log:
        if kind == "rel" and arg[0] == axis:
            if arg[1] and on is None:
                on = t
            elif not arg[1] and on is not None:
                total, on = total + t - on, None
    return total


def test_click_moves_one_small_step_however_long_the_click():
    """One click on an arrow used to move too much. A click (released before tap_hold_ms) is
    now exactly one Step-slider step, no matter how long the mouse button was down."""
    for click_s in (0.03, 0.12, 0.22):
        ctrl, cam, clock = make_single(MotionSettings(speed=1, tap_hold_ms=250))
        _press(ctrl, clock, click_s, pan=1.0)
        run(ctrl, clock, 0.5)
        assert abs(_moved_s(cam, Axis.PAN) - 0.090) < 0.012, (click_s, cam.log)
        assert not cam.moving()


def test_hold_moves_continuously_until_release():
    ctrl, cam, clock = make_single(MotionSettings(speed=1, tap_hold_ms=250))
    _press(ctrl, clock, 1.5, pan=-1.0)
    run(ctrl, clock, 0.3)
    assert 1.1 < _moved_s(cam, Axis.PAN) < 1.35        # starts after 0.25 s, stops on release
    starts = [e for e in cam.log if e[1] == "rel" and e[2] == (Axis.PAN, -1)]
    assert len(starts) == 1                             # one smooth move, no hitch
    assert not cam.moving()


def test_click_step_follows_step_slider():
    small, cam_s, clk_s = make_single(MotionSettings(speed=1))
    big, cam_b, clk_b = make_single(MotionSettings(speed=100))
    for ctrl, clk in ((small, clk_s), (big, clk_b)):
        _press(ctrl, clk, 0.1, tilt=1.0)
        run(ctrl, clk, 1.0)
    assert _moved_s(cam_s, Axis.TILT) < 0.12 and 0.45 < _moved_s(cam_b, Axis.TILT) < 0.55


def test_diagonal_click_in_dominant_mode_steps_pan_then_tilt():
    ctrl, cam, clock = make_single(MotionSettings(speed=1, diagonal_mode="dominant"))
    p0, t0 = cam.pos[Axis.PAN], cam.pos[Axis.TILT]
    _press(ctrl, clock, 0.1, pan=1.0, tilt=1.0)
    run(ctrl, clock, 0.6)
    assert cam.pos[Axis.PAN] > p0 and cam.pos[Axis.TILT] > t0
    assert _moved_s(cam, Axis.PAN) > 0.07 and _moved_s(cam, Axis.TILT) > 0.07
    assert not cam.moving()


def test_quick_double_click_is_two_steps():
    ctrl, cam, clock = make_single(MotionSettings(speed=1))
    _press(ctrl, clock, 0.05, pan=1.0)
    run(ctrl, clock, 0.03)                               # second click while step 1 still runs
    _press(ctrl, clock, 0.05, pan=1.0)
    run(ctrl, clock, 0.6)
    assert abs(_moved_s(cam, Axis.PAN) - 0.18) < 0.03
    assert not cam.moving()


def test_slide_to_new_direction_keeps_moving():
    """Holding the D-pad and sliding to another arrow must not restart the click wait."""
    ctrl, cam, clock = make_single(MotionSettings(speed=1, tap_hold_ms=250))
    for _ in range(5):                                  # hold right 0.5 s (moving after 0.25 s)
        ctrl.move(pan=1.0, source="ui", tap=True)
        run(ctrl, clock, 0.1)
    assert cam.rel[Axis.PAN] == 1
    ctrl.move(tilt=1.0, source="ui", tap=True)          # slide to "up"
    run(ctrl, clock, 0.05)
    assert cam.rel[Axis.TILT] == 1                      # moving at once, no new 0.25 s wait
    _release_all(ctrl, clock)
    assert not cam.moving()


def test_click_released_never_left_running_by_watchdog():
    """Pressed with tap gating and the release never arrives: nothing moves, nothing runs away."""
    ctrl, cam, clock = make_single(MotionSettings(speed=1, tap_hold_ms=250))
    ctrl.move(pan=1.0, source="ui", tap=True)            # ... no heartbeat, no release
    run(ctrl, clock, 1.0)
    assert not cam.moving()


def test_tap_gate_off_moves_at_once():
    ctrl, cam, clock = make_single(MotionSettings(speed=1, tap_hold_ms=0))
    ctrl.move(pan=1.0, source="ui", tap=True)
    ctrl.tick()
    assert cam.rel[Axis.PAN] == 1
    _release_all(ctrl, clock)


def test_zoom_click_is_one_small_step_also_in_sticky_zone():
    ctrl, cam, clock, rate = make_sticky()
    _wait(ctrl, clock, ctrl.set_absolute(Axis.ZOOM, 200))
    run(ctrl, clock, 20.0)
    cam.log.clear()
    ctrl.set_velocity(Axis.ZOOM, 1.0, "ui", tap=True)    # a 0.1 s click on "+"
    run(ctrl, clock, 0.1)
    ctrl.release(Axis.ZOOM, "ui")
    run(ctrl, clock, 4.0)
    sent = [e[2][1] for e in cam.log if e[1] == "abs"]
    assert sent == [212]                                  # +6 % magnification, one command
    assert abs(cam.pos[Axis.ZOOM] - 212) < 1


def test_zoom_clicks_add_up_and_hold_keeps_zooming():
    ctrl, cam, clock, rate = make_sticky()
    _wait(ctrl, clock, ctrl.set_absolute(Axis.ZOOM, 600))
    run(ctrl, clock, 20.0)
    for _ in range(3):                                    # three quick wheel notches
        ctrl.tap(Axis.ZOOM, 1, "ui")
        run(ctrl, clock, 0.12)
    run(ctrl, clock, 3.0)
    assert abs(cam.pos[Axis.ZOOM] - round(round(round(600 * 1.06) * 1.06) * 1.06)) <= 2
    z0 = cam.pos[Axis.ZOOM]
    _zoom_trace(ctrl, cam, clock, 1.5, v=-1.0)            # hold "-" 1.5 s: keeps zooming out
    ctrl.release(Axis.ZOOM)
    run(ctrl, clock, 3.0)
    assert cam.pos[Axis.ZOOM] < z0 - 0.8 * rate


def test_diagonal_starts_both_ways_together():
    """An upper-left move used to go left first, then diagonal. Both motors must get their
    START within 20 ms (measured: then both start in the same video frame)."""
    for diag_s in (0.8, 0.1):                             # a hold and a click
        ctrl, cam, clock = make_single(MotionSettings(speed=1))
        _press(ctrl, clock, diag_s, pan=-1.0, tilt=1.0)
        run(ctrl, clock, 0.6)
        first = {ax: next(e[0] for e in cam.log if e[1] == "rel" and e[2][0] == ax and e[2][1])
                 for ax in (Axis.PAN, Axis.TILT)}
        assert abs(first[Axis.PAN] - first[Axis.TILT]) <= 0.022, (diag_s, first)
        ends = [e[0] for e in cam.log if e[1] == "rel" and e[2][1] == 0]
        assert len(ends) >= 4 and not cam.moving()        # both axes stopped, twice
        if diag_s < 0.25:                                 # the click: one step, not two in a row
            assert min(ends) - min(first.values()) < 0.125


def test_held_zoom_never_waits_between_hops():
    """Holding + / - used to pause 4-6 times on the way. The next hop must be waiting
    in the camera before the running one ends, so the lens itself never has to wait for the app."""
    for start, v, stop in ((100, 1.0, 900), (1000, -1.0, 130)):
        ctrl, cam, clock, rate = make_sticky()
        _wait(ctrl, clock, ctrl.set_absolute(Axis.ZOOM, start))
        run(ctrl, clock, 20.0)
        zs, idle = [cam.pos[Axis.ZOOM]], 0
        t = 0.0
        while (zs[-1] - stop) * v < 0 and t < 15:         # hold the zoom button like the panel does
            ctrl.set_velocity(Axis.ZOOM, v, "ui", tap=True)
            run(ctrl, clock, 1 / 30)
            cam._advance()
            zs.append(cam.pos[Axis.ZOOM])
            if t > 0.3:                                    # (before that it may still be a click)
                idle += Axis.ZOOM not in cam.target        # the lens has nothing to do
            t += 1 / 30
        assert (zs[-1] - stop) * v >= 0, f"did not get there: {zs[-1]}"
        assert idle == 0, f"lens waited for the app in {idle} frames ({start} -> {stop})"
        assert all((b - a) * v > -0.2 for a, b in zip(zs, zs[1:])), "zoomed the wrong way while held"


def test_release_cancels_the_queued_zoom_hop():
    """Released while the next hop is already queued: the lens finishes the running hop only."""
    ctrl, cam, clock, rate = make_sticky()
    _wait(ctrl, clock, ctrl.set_absolute(Axis.ZOOM, 100))
    run(ctrl, clock, 20.0)
    m = ctrl._zoom_model
    for _ in range(200):                                   # hold until a hop is queued
        ctrl.set_velocity(Axis.ZOOM, 1.0, "ui", tap=True)
        run(ctrl, clock, 1 / 60)
        if m.pending is not None and 0.2 < m.eta(clock()) < 0.4 and cam.pos[Axis.ZOOM] > 150:
            break
    hop_end = m.target
    ctrl.release(Axis.ZOOM, "ui")
    run(ctrl, clock, 4.0)
    assert abs(cam.pos[Axis.ZOOM] - hop_end) < 1
    assert ctrl.state.zoom_target == round(hop_end)


def test_stop_button_also_cancels_the_queued_zoom_hop():
    ctrl, cam, clock, rate = make_sticky()
    _wait(ctrl, clock, ctrl.set_absolute(Axis.ZOOM, 100))
    run(ctrl, clock, 20.0)
    zs = _zoom_trace(ctrl, cam, clock, 2.0, v=1.0)
    ctrl.stop_all()
    after = _zoom_trace(ctrl, cam, clock, 5.0)
    assert after[-1] - zs[-1] <= MAX_OVERSHOOT_S * rate
    assert max(after) <= after[-1] + 0.5


# ---------------------------------------------------------------- found in review, 2026-12-12
class IndependentCam(SingleSpeedCam):
    """Like the PTZ Pro 2 while a diagonal blends: a command on one axis leaves the other running."""
    lose_next_stop = False

    def set_rel(self, axis, raw_speed):
        if raw_speed == 0 and self.lose_next_stop and self.rel[axis]:
            self.lose_next_stop = False
            self._record("lost", axis, 0)                  # the USB transfer got lost
            return
        MockCamera.set_rel(self, axis, raw_speed)


def _independent(**kw):
    clock = FakeClock()
    cam = IndependentCam(clock)
    ctrl = MotionController(CameraSettings(), MotionSettings(**kw), lambda: cam, clock=clock, threaded=False)
    ctrl.tick()
    run(ctrl, clock, 0.3)
    cam.log.clear()
    return ctrl, cam, clock


def test_many_fast_clicks_stop_soon_after_the_last_one():
    ctrl, cam, clock = make_single(MotionSettings(speed=100))          # biggest step: 0.5 s
    for _ in range(12):
        _press(ctrl, clock, 0.06, pan=1.0)
        run(ctrl, clock, 0.06)
    t_last = clock()
    run(ctrl, clock, 4.0)
    ends = [e[0] for e in cam.log if e[1] == "rel" and e[2] == (Axis.PAN, 0)]
    starts = [e[0] for e in cam.log if e[1] == "rel" and e[2] == (Axis.PAN, 1)]
    assert max(starts) - t_last < 0.55 and max(ends) - t_last < 1.2    # running step + one waiting
    assert all(abs((b - a) - 0.5) < 0.02 for a, b in zip(starts, [min(e for e in ends if e > s) for s in starts]))


def test_holding_the_other_way_cancels_waiting_click_steps():
    ctrl, cam, clock = make_single(MotionSettings(speed=100))
    for _ in range(2):
        _press(ctrl, clock, 0.06, pan=-1.0)
        run(ctrl, clock, 0.06)
    t0 = clock()
    _press(ctrl, clock, 1.0, pan=1.0)
    run(ctrl, clock, 1.0)
    late = [e for e in cam.log if e[1] == "rel" and e[2] == (Axis.PAN, -1) and e[0] > t0 + 0.25]
    assert not late and not cam.moving()


def test_press_just_past_the_click_limit_still_makes_a_full_step():
    for press_s in (0.255, 0.30):
        ctrl, cam, clock = make_single(MotionSettings(speed=1))
        _press(ctrl, clock, press_s, pan=1.0)
        run(ctrl, clock, 0.5)
        assert 0.08 < _moved_s(cam, Axis.PAN) < 0.11, press_s


def test_axis_leaving_a_diagonal_is_stopped_at_once_and_twice():
    """In a smooth diagonal a START of one axis does not stop the other, so the dropped axis needs
    its own immediate STOP, repeated - also when the first one gets lost on USB."""
    for lost in (False, True):
        ctrl, cam, clock = _independent(speed=1)
        _hold(ctrl, clock, 1.0, pan=1.0, tilt=1.0)
        assert cam.rel[Axis.PAN] == 1 and cam.rel[Axis.TILT] == 1
        cam.lose_next_stop, t0 = lost, clock()
        _hold(ctrl, clock, 1.0, pan=1.0)
        stops = [e[0] - t0 for e in cam.log if e[1] in ("rel", "lost") and e[2] == (Axis.TILT, 0) and e[0] >= t0]
        assert len(stops) >= 2 and stops[0] < 0.005, stops
        assert cam.rel[Axis.TILT] == 0 and cam.rel[Axis.PAN] == 1       # pan goes on
        t1 = clock()
        _release_all(ctrl, clock)
        for ax in (Axis.PAN, Axis.TILT):
            assert len([e for e in cam.log if e[1] == "rel" and e[2] == (ax, 0) and e[0] >= t1]) >= 2
        assert not cam.moving()


def test_stop_holds_while_the_button_is_still_down():
    ctrl, cam, clock = make_single(MotionSettings(speed=1))
    for i in range(20):                                   # arrow key down for 2 s; STOP after 1 s
        if i == 10:
            ctrl.stop_all()
        ctrl.move(pan=1.0, source="key", tap=True)
        run(ctrl, clock, 0.1)
        assert bool(cam.moving()) == (2 < i < 10) or i in (2,), i
    ctrl.release(Axis.PAN, "key")
    _press(ctrl, clock, 0.6, source="key", pan=1.0)       # a new press works again
    run(ctrl, clock, 0.2)
    assert _moved_s(cam, Axis.PAN) > 1.0


class SlowStartZoomCam(StickyZoomCam):
    """A lens that differs from the app's timing model: start delay 0.28 s from rest, speed +/-."""
    factor = 1.0
    ready_at = 0.0

    def _advance(self):
        if self.clock() < self.ready_at:
            self._last = self.clock()
            return
        self._last = max(self._last, min(self.clock(), self.ready_at))
        super()._advance()

    def set_abs(self, axis, value):
        resting = axis == Axis.ZOOM and Axis.ZOOM not in self.target
        super().set_abs(axis, value)
        if resting:
            self.ready_at = self.clock() + 0.28


def _lens(factor=1.0, zoom=100, **kw):
    clock = FakeClock()
    cam = SlowStartZoomCam(clock)
    cam.abs_zoom_rate = 100.0 * factor
    cam.pos[Axis.ZOOM] = float(zoom)
    cam.motion_hints = {"zoom_sticky_below": 475, "zoom_start_in_s": 0.28, "zoom_start_out_s": 0.28,
                        "zoom_lead_in_s": 0.0, "zoom_lead_out_s": 0.0}
    ctrl = MotionController(CameraSettings(), MotionSettings(zoom_full_s=9.0, **kw), lambda: cam, clock=clock,
                            threaded=False)
    ctrl.tick()
    run(ctrl, clock, 0.3)
    cam.log.clear()
    return ctrl, cam, clock


def _watch(ctrl, cam, clock, seconds, each=lambda: None):
    zs, t = [], 0.0
    while t < seconds:
        each()
        run(ctrl, clock, 1 / 30)
        cam._advance()
        zs.append(cam.pos[Axis.ZOOM])
        t += 1 / 30
    return zs


def test_zoom_release_anywhere_stops_within_a_hop_and_never_comes_back():
    worst = {}
    for factor in (0.95, 1.0, 1.05):                       # real lens vs the app's timing model
        for start, v in ((100, 1), (1000, -1)):
            for i in range(8, 160, 3 if factor == 1.0 else 7):
                ctrl, cam, clock = _lens(factor, start)
                held = _watch(ctrl, cam, clock, i * 0.05, lambda: ctrl.set_velocity(Axis.ZOOM, v, "ui", tap=True))
                ctrl.release(Axis.ZOOM, "ui")
                after = _watch(ctrl, cam, clock, 3.0)
                over = (after[-1] - held[-1]) * v / (100 * factor)          # seconds of lens travel
                back = max((z - after[-1]) * v for z in after) / (100 * factor)
                worst["over"] = max(worst.get("over", (0,)), (over, factor, start, i * 0.05))
                worst["back"] = max(worst.get("back", (0,)), (back, factor, start, i * 0.05))
    assert worst["over"][0] < 1.15, worst                  # at most about two short hops, usually < 0.6 s
    assert worst["back"][0] < 0.55, worst                  # (0 when the model fits; timing error after long holds)


def test_slider_zoom_in_the_wide_zone_can_be_stopped():
    """STOP during a slider zoom 100 -> 1000 used to do nothing: the lens ran on for 8 s."""
    for goal, t_stop in ((1000, 1.5), (1000, 3.0), (450, 1.5), (1000, 6.0)):
        ctrl, cam, clock = _lens()
        ctrl.set_absolute(Axis.ZOOM, goal)
        at = _watch(ctrl, cam, clock, t_stop)[-1]
        ctrl.stop_all()
        after = _watch(ctrl, cam, clock, 6.0)
        assert abs(after[-1] - at) < 75, (goal, t_stop, at, after[-1])


def test_slider_goal_is_reached_exactly_in_and_out():
    for a, b in ((100, 1000), (1000, 100), (300, 130), (130, 300), (520, 460), (460, 520), (200, 205)):
        ctrl, cam, clock = _lens(zoom=a)
        ctrl.set_absolute(Axis.ZOOM, b)
        zs = _watch(ctrl, cam, clock, 12.0)
        assert abs(zs[-1] - b) < 1 and ctrl._zoom_goal is None, (a, b, zs[-1])
        assert all((y - x) * (b - a) >= -0.01 for x, y in zip(zs, zs[1:]))      # never the wrong way


def test_stop_right_after_a_preset_recall_also_stops_its_zoom():
    clock = FakeClock()
    cam = PresetCam(clock)
    ctrl = MotionController(CameraSettings(), MotionSettings(zoom_latency_s=0.0), lambda: cam, clock=clock,
                            threaded=False)
    ctrl.tick()
    run(ctrl, clock, 0.3)
    cam.slots[2] = {Axis.PAN: 0.0, Axis.TILT: 0.0, Axis.ZOOM: 1000.0}
    ctrl.hw_preset("recall", 2)
    run(ctrl, clock, 0.1)
    cam.log.clear()
    ctrl.stop_all()
    run(ctrl, clock, 0.1)
    assert [e for e in cam.log if e[1] == "abs" and e[2][0] == Axis.ZOOM and e[2][1] < 500], cam.log


def test_preset_resync_does_not_disturb_a_manual_zoom():
    """10 s after a preset recall the app re-reads the zoom; a zoom button held at that moment must
    still stop on release (the camera reads back the TARGET, i.e. 1000 while zooming in)."""
    clock = FakeClock()
    cam = PresetCam(clock)
    ctrl = MotionController(CameraSettings(), MotionSettings(zoom_latency_s=0.0, zoom_full_s=9.0), lambda: cam,
                            clock=clock, threaded=False)
    ctrl.tick()
    run(ctrl, clock, 0.3)
    cam.slots[2] = {Axis.PAN: 0.0, Axis.TILT: 0.0, Axis.ZOOM: 200.0}
    ctrl.hw_preset("recall", 2)
    run(ctrl, clock, 9.0)
    for _ in range(15):
        ctrl.set_velocity(Axis.ZOOM, 1.0, "ui")
        run(ctrl, clock, 0.1)
    ctrl.release(Axis.ZOOM, "ui")
    run(ctrl, clock, 0.2)
    assert cam.zoom_target < 600


def test_fast_wheel_and_clicks_all_count_in_the_wide_zone():
    ctrl, cam, clock = _lens(zoom=200)
    for _ in range(5):                                     # a fast spin: 30 ms apart
        ctrl.tap(Axis.ZOOM, 1, "ui")
        run(ctrl, clock, 0.03)
    assert abs(_watch(ctrl, cam, clock, 4.0)[-1] - 200 * 1.06 ** 5) < 4
    ctrl, cam, clock = _lens(zoom=200)
    for _ in range(3):                                     # three quick button clicks
        ctrl.set_velocity(Axis.ZOOM, 1.0, "ui", tap=True)
        run(ctrl, clock, 0.08)
        ctrl.release(Axis.ZOOM, "ui")
        run(ctrl, clock, 0.1)
    assert abs(_watch(ctrl, cam, clock, 4.0)[-1] - 200 * 1.06 ** 3) < 4


def test_zoom_buttons_never_go_the_wrong_way_outside_the_limits():
    ctrl, cam, clock = _lens(zoom=800, zoom_max=500)
    zs = _watch(ctrl, cam, clock, 1.0, lambda: ctrl.set_velocity(Axis.ZOOM, 1.0, "ui", tap=True))
    assert min(zs) == 800                                   # "+" beyond the limit: nothing, not zoom-out


def test_auto_zoom_follows_through_the_wide_zone():
    ctrl, cam, clock = _lens(zoom=150)
    zs = _watch(ctrl, cam, clock, 4.0, lambda: ctrl.set_velocity(Axis.ZOOM, 0.4, "tracker", ttl=0.5))
    assert 250 < zs[-1] < 520                              # ~70 units/s wanted, moving all the time
    still = sum(1 for a, b in zip(zs[15:], zs[16:]) if b - a < 0.05)
    assert still < 0.35 * len(zs)
    at = zs[-1]
    assert _watch(ctrl, cam, clock, 4.0)[-1] - at < 75     # tracker silent -> rests within a hop
