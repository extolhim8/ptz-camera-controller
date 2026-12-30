"""The floating panel with the simulated camera (headless): compact size and the live zoom slider."""
import os
import time

import pytest

from ptzcontrol.camera.base import Axis
from ptzcontrol.camera.mock import MockCamera, SimWorld

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")


@pytest.fixture
def panel_app(tmp_path, monkeypatch):
    from PySide6.QtWidgets import QApplication

    import ptzcontrol.ui.app as app_mod
    from ptzcontrol.__main__ import parse_args
    from ptzcontrol.ui import style
    cfg = tmp_path / "config.json"
    cfg.write_text('{"version": 4, "camera": {"backend": "mock"}, "video": {"source": "mock"}, '
                   '"ui": {"gamepad": false, "size": [366, 622]}}')
    monkeypatch.setattr(app_mod, "config_path", lambda: cfg)
    cam = MockCamera(world=SimWorld())
    del cam.caps.relative[Axis.ZOOM]                  # absolute-only zoom like the PTZ Pro 2 ...
    cam.motion_hints = {"zoom_sticky_below": 475}
    cam.abs_zoom_rate = 225.0                         # ... and 4 s for the whole range (zoom_full_s)
    monkeypatch.setattr(app_mod.App, "_make_camera", lambda self: cam)
    qapp = QApplication.instance() or QApplication([])
    qapp.setStyleSheet(style.QSS)
    app = app_mod.App(qapp, parse_args(["--mock"]))

    def wait(seconds, until=lambda: False):
        end = time.monotonic() + seconds
        while time.monotonic() < end and not until():
            qapp.processEvents()
            time.sleep(0.005)
    wait(5, lambda: app.ctrl.state.connected and app.panel.zoom_slider.maximum() == 1000)
    yield app, cam, wait
    app.engine.shutdown()
    app.ctrl.shutdown()
    app.tray.hide()
    app.panel.close()


def test_compact_makes_the_window_smaller_and_back(panel_app):
    app, _cam, wait = panel_app
    p = app.panel
    wait(0.8)
    full = (p.width(), p.height())
    p.toggle_compact()
    wait(0.8)
    small = (p.width(), p.height())
    assert small[0] < full[0] and small[1] < 0.75 * full[1], (full, small)
    assert p.zoom_slider.isVisible() and p.btn_stop.isVisible() and not p.auto_section.isVisible()
    p.show_status("A long message that must not make the small window any bigger than it was before " * 2)
    wait(0.2)
    assert (p.width(), p.height()) == small
    p.toggle_compact()
    wait(0.8)
    assert (p.width(), p.height()) == full            # the big size comes back
    p.toggle_compact()
    p.resize(small[0] + 60, small[1] + 40)            # each mode remembers its own size
    wait(0.8)
    p.toggle_compact()
    p.toggle_compact()
    assert (p.width(), p.height()) == (small[0] + 60, small[1] + 40)
    assert app.cfg.ui.size == list(full)


def test_zoom_slider_is_live_and_keeps_the_goal(panel_app):
    """The camera starts while the slider is still held; after letting go the handle stays at the
    goal while the marker (the lens) catches up."""
    app, cam, wait = panel_app
    s = app.panel.zoom_slider
    s.setSliderDown(True)
    for v in (500, 700, 900):
        s.setSliderPosition(v)
        wait(0.15)
    sent = [e[2][1] for e in cam.log if e[1] == "abs"]
    assert sent, "nothing was sent before the slider was let go"
    s.setSliderDown(False)
    wait(0.9)
    assert s.value() == 900 and s._lens < 600         # goal vs where the lens really is
    wait(6, lambda: abs(cam.get_abs(Axis.ZOOM) - 900) < 1)
    wait(1.2)
    assert s.value() == 900 and abs(s._lens - 900) <= 2 and app.panel._zoom_goal is None
    assert [e[2][1] for e in cam.log if e[1] == "abs"][-1] == 900
    assert app.panel.zoom_cap.text() == "Zoom 9.0×"


def test_zoom_slider_lets_go_when_something_else_zooms(panel_app):
    app, cam, wait = panel_app
    s = app.panel.zoom_slider
    s.setSliderDown(True)
    s.setSliderPosition(1000)
    s.setSliderDown(False)
    wait(3.0, lambda: cam.get_abs(Axis.ZOOM) > 600)
    app.stop_all()                                     # STOP on the way: the handle goes to the lens
    wait(1.5)
    assert app.panel._zoom_goal is None
    assert abs(s.value() - cam.get_abs(Axis.ZOOM)) < 40 and s.value() < 900


def test_stop_while_dragging_the_zoom_slider_stays_stopped(panel_app):
    app, cam, wait = panel_app
    s = app.panel.zoom_slider
    s.setSliderDown(True)
    s.setSliderPosition(1000)
    wait(0.8)
    app.stop_all()                                     # Space / hotkey while the mouse is still down
    wait(0.3)
    s.setSliderDown(False)                             # ... and only now let go
    wait(2.0)
    assert cam.get_abs(Axis.ZOOM) < 600
