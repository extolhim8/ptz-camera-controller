"""Headless UI smoke test: start the app in mock mode, exercise it, save screenshots.

    QT_QPA_PLATFORM=offscreen python tools/ui_smoke.py out_dir

Settings: every page is saved as settings_<page>.png (the window as it opens),
settings_<page>_basic.png and settings_<page>_advanced.png (the whole page without scrolling).
"""
import os
import sys
import tempfile
import traceback
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
os.environ.setdefault("PTZ_DATA_DIR", tempfile.mkdtemp(prefix="ptz-smoke-"))
if sys.platform == "win32":     # the offscreen platform finds no fonts by itself (text = empty boxes)
    os.environ.setdefault("QT_QPA_FONTDIR", os.path.join(os.environ.get("WINDIR", r"C:\Windows"), "Fonts"))

from PySide6.QtCore import QTimer  # noqa: E402
from PySide6.QtWidgets import QApplication, QScrollArea  # noqa: E402

from ptzcontrol.__main__ import parse_args  # noqa: E402
from ptzcontrol.ui import style  # noqa: E402
from ptzcontrol.ui.app import App, setup_logging  # noqa: E402

out = Path(sys.argv[1] if len(sys.argv) > 1 else ".")
out.mkdir(parents=True, exist_ok=True)
setup_logging()
qapp = QApplication([])
qapp.setStyleSheet(style.QSS)
app = App(qapp, parse_args(["--mock"]))
steps = []


def step(ms, fn):
    steps.append((ms, fn))


step(800, lambda: app.panel.dpad.vectorChanged.emit(1.0, 0.0))
step(1300, lambda: app.panel.dpad.released.emit())
step(1500, lambda: app.save_preset(1))
step(1700, lambda: app.set_tracking(True))
step(1800, lambda: app.toggle_preview())
step(2600, lambda: app.engine.select_at(0.5, 0.5))
step(5500, lambda: app.panel.grab().save(str(out / "panel.png")))
step(5600, lambda: app.preview.grab().save(str(out / "preview.png")))
step(5700, lambda: app.panel.set_pad_mode("joystick"))
step(5900, lambda: app.panel.grab().save(str(out / "panel_joystick.png")))


def settings_dialog():
    """Build the Settings window, check it, and save every page (basic and advanced)."""
    import dataclasses
    import re
    from ptzcontrol.ui.settings_dialog import FIELDS, SettingsDialog
    app.list_camera_names = lambda: ["PTZ Pro 2"]                      # don't look for real hardware
    app.list_video_devices = lambda: ["OBS Virtual Camera", "NDI Webcam Video 1", "PTZ Pro 2"]
    dlg = SettingsDialog(app, "Video source")
    assert dlg.tabs.currentIndex() == list(FIELDS).index("Tracking video"), "old page names must still work"
    before = dataclasses.asdict(app.cfg)
    assert dataclasses.asdict(dlg._collect()) == before, "opening Settings must not change any value"
    assert len(dlg._rows) == sum(len(rows) for rows in FIELDS.values()), "a row is missing (see the log)"
    next(r for r in dlg._rows if r.name == "source").set("obs")       # show the OBS rows, like at church
    for i, name in enumerate(FIELDS):
        slug = re.sub(r"[^a-z]+", "_", name.lower())
        dlg.tabs.setCurrentIndex(i)
        for mode in ("basic", "advanced"):
            dlg.chk_adv.setChecked(mode == "advanced")
            scroll = dlg.tabs.widget(i).findChild(QScrollArea)
            page, view = scroll.widget(), scroll.viewport()
            for _ in range(4):                                         # let the page find its height
                dlg.grab()
                qapp.processEvents()
            if mode == "basic":
                dlg.grab().save(str(out / f"settings_{slug}.png"))
            assert page.height() >= page.layout().heightForWidth(page.width()), f"{name}: text is cut off"
            page.grab().save(str(out / f"settings_{slug}_{mode}.png"))
            assert page.minimumSizeHint().width() <= view.width(), f"{name}: wider than the window"
    dlg.close()
    print("SETTINGS OK")


def finish():
    """Last step: the Settings window (it handles events itself, so nothing may be scheduled after it)."""
    global failed
    try:
        settings_dialog()
    except Exception:  # noqa: BLE001
        failed = True
        traceback.print_exc()
    app.quit()


failed = False
step(5950, lambda: print("STATE", app.ctrl.state.connected, app.ctrl.state.positions, app.engine.lock.state))
step(6000, finish)
for ms, fn in steps:
    QTimer.singleShot(ms, fn)
code = qapp.exec()
sys.exit(1 if failed else code)
