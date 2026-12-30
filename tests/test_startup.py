"""Requirement: starting the app must never move the camera - no pan/tilt, no zoom, no
focus change, nothing until the operator touches a control. Only STOP commands (relative 0,
the safety net against a move left running) may reach the camera."""
import json
import os
import time

from conftest import FakeClock

from ptzcontrol.camera.base import Axis
from ptzcontrol.camera.mock import MockCamera, SimWorld
from ptzcontrol.config import CameraSettings, MotionSettings
from ptzcontrol.motion.controller import MotionController


def _only_stops(log) -> list:
    """Entries that change the camera (anything but a zero relative command)."""
    bad = []
    for _t, cmd, args in log:
        if cmd == "rel" and args[1] == 0:
            continue
        if cmd == "rel_pt" and args == (0, 0):
            continue
        bad.append((cmd, args))
    return bad


def test_controller_connect_and_idle_sends_only_stops():
    clock = FakeClock()
    cam = MockCamera(world=SimWorld(), clock=clock)
    ctrl = MotionController(CameraSettings(), MotionSettings(), lambda: cam, clock=clock, threaded=False)
    for _ in range(90):                     # connect + 3 s idle
        ctrl.tick()
        clock.advance(1 / 30)
    assert ctrl.state.connected
    assert not _only_stops(cam.log), cam.log


def test_stop_button_changes_nothing_on_a_resting_camera():
    """STOP must not re-send zoom/focus positions (that would switch autofocus off or jump the
    zoom to a stale value) when nothing is moving."""
    clock = FakeClock()
    cam = MockCamera(world=SimWorld(), clock=clock)
    ctrl = MotionController(CameraSettings(zoom_mode="absolute", focus_mode="absolute"), MotionSettings(),
                            lambda: cam, clock=clock, threaded=False)
    for _ in range(30):
        ctrl.tick()
        clock.advance(1 / 30)
    cam.log.clear()
    ctrl.stop_all()
    for _ in range(10):
        ctrl.tick()
        clock.advance(1 / 30)
    assert not _only_stops(cam.log), cam.log
    assert cam.auto_focus is True


def test_app_startup_never_moves_the_camera(tmp_path, monkeypatch):
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtCore import QCoreApplication
    from PySide6.QtWidgets import QApplication

    import ptzcontrol.ui.app as app_mod
    from ptzcontrol.__main__ import parse_args

    # an old config that asked for motion at startup (Auto Track, Auto Zoom, preset 2, AF off)
    cfg_file = tmp_path / "config.json"
    cfg_file.write_text(json.dumps({
        "version": 2,
        "camera": {"backend": "mock"},
        "startup": {"auto_track": True, "auto_zoom": True, "auto_focus": False, "recall_preset": 2},
        "video": {"source": "mock"},
        "ui": {"gamepad": False, "global_hotkeys": False},
        "presets": {"mock:simulated ptz": {"2": {"name": "Pulpit", "pan": 30, "tilt": 5, "zoom": 400}}},
    }))
    monkeypatch.setattr(app_mod, "config_path", lambda: cfg_file)
    cam = MockCamera(world=SimWorld())
    monkeypatch.setattr(app_mod.App, "_make_camera", lambda self: cam)

    qapp = QApplication.instance() or QApplication([])
    app = app_mod.App(qapp, parse_args(["--mock"]))
    try:
        end = time.monotonic() + 2.0
        while time.monotonic() < end:
            QCoreApplication.processEvents()
            time.sleep(0.02)
        assert app.ctrl.state.connected
        assert not app.engine.track_enabled and not app.engine.zoom_enabled
        assert not _only_stops(cam.log), cam.log
        assert cam.pos[Axis.PAN] == 0 and cam.pos[Axis.ZOOM] == cam.caps.absolute[Axis.ZOOM].min
    finally:
        app.engine.shutdown()
        app.ctrl.shutdown()
        app.tray.hide()
        app.panel.close()
