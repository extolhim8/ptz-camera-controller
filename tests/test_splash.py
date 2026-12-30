"""Start-up picture (ui/splash.py): quick to show, never left behind, never a reason to fail."""
import ast
import os
import subprocess
import sys
import time
from pathlib import Path

import numpy as np
import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtGui import QImage  # noqa: E402

from ptzcontrol import __version__  # noqa: E402
from ptzcontrol.ui import splash as sp  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]


def test_nothing_heavy_is_loaded_before_the_splash():
    code = ("import sys, ptzcontrol.__main__, ptzcontrol.ui.splash; "
            "print([m for m in ('numpy', 'cv2', 'onnxruntime', 'ptzcontrol.ui.app') if m in sys.modules])")
    env = dict(os.environ, PYTHONPATH=str(ROOT / "src"))
    out = subprocess.run([sys.executable, "-c", code], env=env, capture_output=True, text=True, timeout=60)
    assert out.stdout.strip() == "[]", out.stdout + out.stderr


def test_picture_fits_the_exe_and_is_up_to_date():
    img = QImage(str(ROOT / "assets" / "splash.png"))
    assert (img.width(), img.height()) == (sp.WIDTH, sp.HEIGHT)
    assert img.width() <= 760 and img.height() <= 480       # more needs Pillow at build time
    assert not img.hasAlphaChannel()
    px = np.frombuffer(img.convertToFormat(QImage.Format.Format_RGB32).constBits(), np.uint32) & 0xFFFFFF
    assert not (px == 0xFF00FF).any()                       # this colour would become a hole
    assert img.text("Version") == __version__, "run: python tools/make_splash.py"


def test_spec_uses_the_same_text_place():
    tree = ast.parse((ROOT / "packaging" / "ptzcontrol.spec").read_text(encoding="utf-8"))
    calls = {n.func.id: n for n in ast.walk(tree) if isinstance(n, ast.Call) and isinstance(n.func, ast.Name)}
    kw = {k.arg: k.value for k in calls["Splash"].keywords}
    assert ast.literal_eval(kw["text_pos"]) == sp.TEXT_POS
    assert ast.literal_eval(kw["text_size"]) == -sp.TEXT_PX
    assert ast.literal_eval(kw["text_color"]) == sp.TEXT_COLOR
    assert "splash" in [a.id for a in calls["EXE"].args if isinstance(a, ast.Name)]
    assert "splash.binaries" in [ast.unparse(a) for a in calls["COLLECT"].args]     # else: no splash


class FakePyiSplash:
    """Stands in for PyInstaller's pyi_splash module."""

    def __init__(self, broken=False):
        self.texts, self.closed, self.broken = [], 0, broken

    def is_alive(self):
        return not self.closed

    def update_text(self, text):
        if self.broken:
            raise ConnectionError("gone")
        assert not self.closed
        self.texts.append(text)

    def close(self):
        self.closed += 1


@pytest.fixture
def exe(monkeypatch):
    """Pretend to be PTZController.exe with its splash on screen."""
    def start(**kw):
        fake = FakePyiSplash(**kw)
        monkeypatch.setattr(sys, "frozen", True, raising=False)
        monkeypatch.setitem(sys.modules, "pyi_splash", fake)
        return fake
    return start


def _wait_for(cond, timeout=3.0):
    end = time.monotonic() + timeout
    while not cond() and time.monotonic() < end:
        time.sleep(0.01)
    assert cond()


def test_exe_splash_shows_stages_and_keeps_moving(exe, monkeypatch):
    monkeypatch.setattr(sp, "STILL_LOADING_S", 1.0)
    fake = exe()
    s = sp.Splash()
    s.status("Loading")
    assert fake.texts[0] == "Loading..."
    _wait_for(lambda: "Loading." in fake.texts)                                     # the dots move
    _wait_for(lambda: any(t.startswith(sp.STILL_LOADING) for t in fake.texts))      # slow first start
    s.status("Opening the controls")                                                # a new stage is shown again
    assert fake.texts[-1] == "Opening the controls..."
    s.close()
    s.close()
    n = len(fake.texts)
    s.status("too late")
    time.sleep(0.5)
    assert fake.closed == 1 and len(fake.texts) == n


def test_broken_exe_splash_does_not_stop_the_app(exe):
    fake = exe(broken=True)
    s = sp.Splash()
    s.status("Loading")
    s.close()
    assert fake.closed == 1


def test_source_run_shows_a_window_until_closed():
    s = sp.Splash()
    win = s._win
    assert isinstance(win, sp._QtSplash) and win.isVisible()
    t0 = time.monotonic()
    s.status("Loading")
    assert time.monotonic() - t0 < 0.5                  # QSplashScreen would wait 1 s here
    s.close()
    assert not s.visible and not win.isVisible()


def test_splash_goes_away_when_the_start_fails(monkeypatch):
    import ptzcontrol.__main__ as entry
    import ptzcontrol.ui.app as app_mod
    seen = []

    def failing_run(args, splash):
        seen.append(splash)
        assert splash.visible
        raise RuntimeError("start failed")

    monkeypatch.setattr(app_mod, "run", failing_run)
    with pytest.raises(RuntimeError):
        entry.main(["--mock"])
    assert not seen[0].visible
