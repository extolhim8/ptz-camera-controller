"""Application wiring: config, motion controller, tracking engine, panel, tray, hotkeys."""
from __future__ import annotations

import logging
import sys
from concurrent.futures import Future
from logging.handlers import RotatingFileHandler

from PySide6.QtCore import QLockFile, QObject, QPointF, QRectF, Qt, QTimer, QUrl, Signal
from PySide6.QtGui import QAction, QColor, QDesktopServices, QIcon, QPainter, QPixmap
from PySide6.QtWidgets import (QApplication, QInputDialog, QMenu, QMessageBox, QSystemTrayIcon)

from .. import APP_NAME, __version__
from ..camera import registry
from ..config import AppConfig, load_config, save_config
from ..motion.controller import MotionController
from ..paths import config_path, data_dir, log_dir
from ..tracking.engine import TrackingEngine
from . import style
from .panel import FloatingPanel

log = logging.getLogger(__name__)


def setup_logging(verbose: bool = False) -> None:
    root = logging.getLogger()
    root.setLevel(logging.DEBUG if verbose else logging.INFO)
    fmt = logging.Formatter("%(asctime)s %(levelname)-7s %(threadName)-13s %(name)s: %(message)s")
    fh = RotatingFileHandler(log_dir() / "ptz.log", maxBytes=2_000_000, backupCount=3, encoding="utf-8")
    fh.setFormatter(fmt)
    root.addHandler(fh)
    sh = logging.StreamHandler()
    sh.setFormatter(fmt)
    root.addHandler(sh)
    for noisy in ("comtypes", "PIL", "urllib3", "websocket"):
        logging.getLogger(noisy).setLevel(logging.WARNING)
    logging.getLogger("obsws_python").setLevel(logging.CRITICAL)   # we report OBS problems in plain words


def make_icon() -> QIcon:
    pm = QPixmap(64, 64)
    pm.fill(Qt.transparent)
    p = QPainter(pm)
    p.setRenderHint(QPainter.Antialiasing)
    p.setPen(Qt.NoPen)
    p.setBrush(QColor(style.ACCENT))
    p.drawRoundedRect(QRectF(6, 20, 52, 34), 9, 9)
    p.drawRoundedRect(QRectF(22, 8, 20, 14), 4, 4)
    p.setBrush(QColor(style.BG))
    p.drawEllipse(QPointF(32, 37), 12, 12)
    p.setBrush(QColor("#9cc3ff"))
    p.drawEllipse(QPointF(32, 37), 6, 6)
    p.end()
    return QIcon(pm)


class App(QObject):
    cameraState = Signal(object)
    trackingSnapshot = Signal(object)
    presetsChanged = Signal()
    _presetCaptured = Signal(int, object)
    _jobFailed = Signal(str)
    _goHome = Signal()

    def __init__(self, qapp: QApplication, args):
        super().__init__()
        self.qapp = qapp
        self.cfg: AppConfig = load_config(config_path())
        if args.mock:
            self.cfg.camera.backend = "mock"
            if self.cfg.video.source in ("none", "", "obs", "direct"):
                self.cfg.video.source = "mock"      # demo mode: simulated people, no real camera picture
        if args.camera:
            self.cfg.camera.device = args.camera
        if args.source:
            self.cfg.video.source = args.source
        self._camera_key = ""
        self.preview = None
        self.hotkeys = None
        self._hw_saving: dict = {}         # slot -> Future of a camera-preset save in flight
        self.gamepad = None

        self.ctrl = MotionController(self.cfg.camera, self.cfg.motion, self._make_camera,
                                     thread_init=registry.thread_init, thread_uninit=registry.thread_uninit)
        self.ctrl.add_listener(self.cameraState.emit)
        self.engine = TrackingEngine(self.ctrl, self.cfg.video, self.cfg.tracking)
        self.engine.add_listener(self.trackingSnapshot.emit)
        self.engine.on_go_home = self._goHome.emit

        self.cameraState.connect(self._on_camera_state)
        self._presetCaptured.connect(self._store_preset)
        self._jobFailed.connect(lambda msg: self.panel.show_status(msg))
        self._goHome.connect(lambda: self.recall_preset(1, from_tracker=True))

        self._save_timer = QTimer(self)
        self._save_timer.setSingleShot(True)
        self._save_timer.setInterval(800)
        self._save_timer.timeout.connect(self.save_config)

        self.icon = make_icon()
        qapp.setWindowIcon(self.icon)
        self.panel = FloatingPanel(self)
        self._build_tray()
        self._apply_hotkeys()
        self._apply_gamepad()

        self.ctrl.start()
        self.engine.start()
        st = self.cfg.startup
        # Starting the app never moves the camera: Auto Track / Auto Zoom start off, no preset
        # is recalled, focus is left alone. Only the operator's first touch moves it.
        self.set_tracking(False, from_ui=False, quiet=True)
        self.set_auto_zoom(False, from_ui=False)
        self._place_panel()
        if not st.start_minimized:
            self.panel.show()
        if st.show_preview:
            self.toggle_preview()

    # ------------------------------------------------------------------ camera
    def _make_camera(self):
        return registry.create_camera(self.cfg.camera.backend, self.cfg.camera.device)

    def _on_camera_state(self, st) -> None:
        if st.connected:
            changed = st.key != self._camera_key
            self._camera_key = st.key
            if changed:
                self.presetsChanged.emit()
            # (no commands on connect: the camera keeps its view, zoom and focus mode)
        if hasattr(self, "tray"):
            self.tray.setToolTip(f"{APP_NAME} — {st.model if st.connected else 'no camera'}")

    def _watch(self, fut: Future, what: str) -> None:
        def done(f: Future):
            if f.exception() is not None:
                self._jobFailed.emit(f"{what}: {f.exception()}")
        fut.add_done_callback(done)

    def list_camera_names(self) -> list[str]:
        try:
            cams = registry.list_cameras(include_mock=False)
        except Exception:  # noqa: BLE001
            return []
        cams.sort(key=lambda c: not registry.is_probably_ptz(c))
        return [c.name for c in cams]

    def list_video_devices(self) -> list[str]:
        if sys.platform != "win32":
            return []
        try:
            from ..camera.uvc_windows import list_devices
            return [d.name for d in list_devices()]
        except Exception:  # noqa: BLE001
            return []

    def list_obs_sources(self, video) -> list[str]:
        from ..video.sources import obs_list_sources
        return obs_list_sources(video.obs_host, video.obs_port, video.obs_password)

    # ------------------------------------------------------------------ actions
    def stop_all(self) -> None:
        was_auto = self.engine.track_enabled or self.engine.zoom_enabled
        self.panel.drop_zoom_goal()
        self.ctrl.stop_all()
        self.ctrl.note_manual()
        if was_auto:
            self.set_tracking(False, from_ui=False)
            self.set_auto_zoom(False, from_ui=False)
            self.panel.show_status("Stopped — Auto Track / Auto Zoom turned off")
        else:
            self.panel.show_status("Stopped")

    def set_tracking(self, on: bool, from_ui: bool = True, quiet: bool = False) -> None:
        if on and (self.cfg.video.source or "none") == "none":
            on = False
            if not quiet:
                self.panel.show_status("Auto Track needs a video source — choose one in Settings › Tracking video", 8000)
                QTimer.singleShot(0, lambda: self.open_settings("Tracking video"))
        self.engine.set_tracking(on)
        self.panel.set_toggles(self.engine.track_enabled, self.engine.zoom_enabled)
        if hasattr(self, "tray_track"):
            self.tray_track.setChecked(self.engine.track_enabled)

    def set_auto_zoom(self, on: bool, from_ui: bool = True) -> None:
        if on and (self.cfg.video.source or "none") == "none":
            on = False
            if from_ui:
                self.panel.show_status("Auto Zoom needs a video source — Settings › Tracking video", 8000)
        self.engine.set_auto_zoom(on)
        self.panel.set_toggles(self.engine.track_enabled, self.engine.zoom_enabled)

    def set_autofocus(self, on: bool) -> None:
        self._watch(self.ctrl.set_autofocus(on), "Autofocus")

    # ------------------------------------------------------------------ presets
    def current_presets(self) -> dict:
        return self.cfg.presets.get(self._camera_key or "default", {})

    def recall_preset(self, slot: int, from_tracker: bool = False, quiet: bool = False) -> None:
        p = self.current_presets().get(str(slot))
        if p is None:
            if not quiet:
                self.panel.show_status(f"Preset {slot} is empty — Ctrl+click (or hold) its button to save")
                self.panel.flash_preset(slot, ok=False)
            return
        self.panel.drop_zoom_goal()
        if not from_tracker and (self.engine.track_enabled or self.engine.zoom_enabled):
            self.set_tracking(False, from_ui=False)
            self.set_auto_zoom(False, from_ui=False)
            self.panel.show_status(f"{p.get('name') or f'Preset {slot}'} — Auto Track paused")
        if p.get("hw") and slot <= self._hw_slots():
            # the camera returns to its own stored pan/tilt/zoom (exact, even without position read-back)
            focus = {"autofocus": p.get("autofocus"), "focus": p.get("focus")}
            self._watch(self.ctrl.hw_preset("recall", slot, focus=focus), f"Preset {slot}")
        else:
            self._watch(self.ctrl.goto(p, duration=self.cfg.motion.preset_transition_s), f"Preset {slot}")
        self.panel.flash_preset(slot)

    def _hw_slots(self) -> int:
        """Number of presets the camera itself can store (Logitech PTZ: 8), 0 if none."""
        st = self.ctrl.state
        return int(getattr(st.caps, "hw_presets", 0) or 0) if st.connected and st.caps else 0

    def save_preset(self, slot: int) -> None:
        if 0 < slot <= self._hw_slots():
            self._hw_saving[slot] = self.ctrl.hw_preset("save", slot)
        fut = self.ctrl.capture_position()          # zoom/focus (+ pan/tilt where readable) as well
        fut.add_done_callback(lambda f: self._presetCaptured.emit(slot, f))

    def camera_home(self) -> None:
        if self._hw_slots():
            self.set_tracking(False, from_ui=False)
            self._watch(self.ctrl.hw_preset("home"), "Camera home")
            self.panel.show_status("Camera home position")

    def _store_preset(self, slot: int, fut: Future) -> None:
        if fut.exception() is not None or not fut.result():
            self.panel.show_status(f"Could not read camera position: {fut.exception()}")
            self.panel.flash_preset(slot, ok=False)
            return
        key = self._camera_key or "default"
        presets = self.cfg.presets.setdefault(key, {})
        old = presets.get(str(slot), {})
        data = dict(fut.result())
        data["name"] = old.get("name") or ("Home" if slot == 1 else f"Preset {slot}")
        hw = self._hw_saving.pop(slot, None)
        hw_err = None if hw is None or not hw.done() else hw.exception()
        if hw is not None and hw.done() and hw_err is None:
            data["hw"] = True
        presets[str(slot)] = data
        self.save_config()
        self.presetsChanged.emit()
        self.panel.flash_preset(slot)
        if data.get("hw"):
            self.panel.show_status(f"Saved {data['name']} — stored in the camera (pan, tilt and zoom)")
        elif "pan" not in data and "tilt" not in data:
            if hw_err is not None:
                self.panel.show_status(f"Camera preset failed ({hw_err}) — saved zoom/focus only", 9000)
                return
            self.panel.show_status(f"Saved {data['name']} — zoom/focus only: this camera can't report "
                                   "its pan/tilt position (pan/tilt presets are being worked on)", 9000)
        else:
            self.panel.show_status(f"Saved {data['name']}")

    def preset_menu(self, slot: int, pos) -> None:
        presets = self.current_presets()
        p = presets.get(str(slot))
        m = QMenu()
        if p is not None:                       # only actions that make sense for this button
            m.addAction("Go to", lambda: self.recall_preset(slot))
            m.addAction("Save current view here (replace)", lambda: self.save_preset(slot))
            m.addAction("Rename…", lambda: self._rename_preset(slot))
        else:
            m.addAction("Save current view here", lambda: self.save_preset(slot))
        if self._hw_slots():
            m.addSeparator()
            m.addAction("Camera's home position", self.camera_home)
        if p is not None:
            m.addSeparator()
            m.addAction("Clear", lambda: self._clear_preset(slot))
        m.exec(pos)

    def _rename_preset(self, slot: int) -> None:
        p = self.current_presets().get(str(slot))
        if p is None:
            return
        name, ok = QInputDialog.getText(self.panel, "Rename preset", f"Name for preset {slot}:", text=p.get("name", ""))
        if ok:
            p["name"] = name.strip()[:24]
            self.save_config()
            self.presetsChanged.emit()

    def _clear_preset(self, slot: int) -> None:
        self.current_presets().pop(str(slot), None)
        self.save_config()
        self.presetsChanged.emit()

    # ------------------------------------------------------------------ windows
    def _place_panel(self) -> None:
        pos = self.cfg.ui.position
        screen = self.qapp.primaryScreen().availableGeometry()
        if pos and len(pos) == 2 and any(s.availableGeometry().contains(int(pos[0]) + 20, int(pos[1]) + 20)
                                         for s in self.qapp.screens()):
            self.panel.move(int(pos[0]), int(pos[1]))
        else:
            self.panel.move(screen.right() - self.panel.width() - 24, screen.top() + 80)

    def toggle_preview(self) -> None:
        from .preview import PreviewWindow
        if self.preview is None:
            self.preview = PreviewWindow(self)
        if self.preview.isVisible():
            self.preview.close()
            return
        self.preview.show()
        self.preview.raise_()
        self.engine.preview_wanted = True
        self.panel.btn_preview.setChecked(True)

    def preview_closed(self) -> None:
        self.engine.preview_wanted = False
        self.panel.btn_preview.setChecked(False)
        self.save_config_later()

    def show_help(self) -> None:
        from .help import HelpDialog
        if getattr(self, "_help", None) is None:
            self._help = HelpDialog(self.panel)
        self._help.show()
        self._help.raise_()
        self._help.activateWindow()

    def open_settings(self, tab: str = "") -> None:
        from .settings_dialog import SettingsDialog
        dlg = SettingsDialog(self, tab if isinstance(tab, str) else "")
        dlg.exec()

    def apply_settings(self, new: AppConfig) -> None:
        old = self.cfg
        reconnect = (old.camera.backend, old.camera.device) != (new.camera.backend, new.camera.device) or \
            (old.camera.pan_tilt_mode, old.camera.zoom_mode, old.camera.focus_mode) != \
            (new.camera.pan_tilt_mode, new.camera.zoom_mode, new.camera.focus_mode)
        new.presets = old.presets               # presets are edited from the panel, not the dialog
        new.ui.position = old.ui.position
        new.ui.size, new.ui.compact_size = old.ui.size, old.ui.compact_size
        new.ui.compact = old.ui.compact
        self.cfg = new
        self.panel.cfg = new
        self.ctrl.update_settings(new.camera, new.motion, reconnect=reconnect)
        self.engine.configure(new.video, new.tracking)
        self.panel.joy.gamma = new.motion.joystick_gamma
        self.panel.speed.setValue(new.motion.speed)
        self.panel.apply_window_flags()
        self.panel.refresh_presets()
        self._apply_hotkeys()
        self._apply_gamepad()
        if self.gamepad is not None:
            self.gamepad.mapper.gamma = new.motion.joystick_gamma
        self.save_config()

    def _apply_gamepad(self) -> None:
        want = self.cfg.ui.gamepad
        if want and self.gamepad is None:
            from .gamepad import GamepadController
            pad = GamepadController(self)
            if pad.start():
                self.gamepad = pad
        elif not want and self.gamepad is not None:
            self.gamepad.stop()
            self.gamepad = None

    def _apply_hotkeys(self) -> None:
        want = self.cfg.ui.global_hotkeys
        if want and self.hotkeys is None:
            from .hotkeys import GlobalHotkeys
            self.hotkeys = GlobalHotkeys(self)
            if not self.hotkeys.start():
                self.hotkeys = None
                self.panel.show_status("Global hotkeys need the 'pynput' package (run setup.bat)")
        elif not want and self.hotkeys is not None:
            self.hotkeys.stop()
            self.hotkeys = None

    def hide_panel(self) -> None:
        self.ctrl.release(source="ui")
        self.panel.hide()
        if QSystemTrayIcon.isSystemTrayAvailable() and not getattr(self, "_told_tray", False):
            self._told_tray = True
            self.tray.showMessage(APP_NAME, "Still running here. Click the tray icon to show the controls.",
                                  self.icon, 3000)

    def show_panel(self) -> None:
        self.panel.show()
        self.panel.raise_()
        self.panel.activateWindow()

    def _build_tray(self) -> None:
        self.tray = QSystemTrayIcon(self.icon, self)
        self.tray.setToolTip(APP_NAME)
        m = QMenu()
        m.addAction("Show controls", self.show_panel)
        m.addAction("Tracking preview", self.toggle_preview)
        self.tray_track = QAction("Auto Track", m, checkable=True)
        self.tray_track.toggled.connect(lambda on: self.set_tracking(on))
        m.addAction(self.tray_track)
        m.addAction("STOP", self.stop_all)
        m.addSeparator()
        m.addAction("Settings…", self.open_settings)
        m.addAction("Open data folder", lambda: QDesktopServices.openUrl(QUrl.fromLocalFile(str(data_dir()))))
        m.addSeparator()
        m.addAction("Quit", self.quit)
        self.tray.setContextMenu(m)
        self.tray.activated.connect(
            lambda reason: reason == QSystemTrayIcon.Trigger and (
                self.panel.hide() if self.panel.isVisible() else self.show_panel()))
        self.tray.show()

    # ------------------------------------------------------------------ persistence / exit
    def save_config_later(self) -> None:
        self._save_timer.start()

    def save_config(self) -> None:
        try:
            save_config(self.cfg, config_path())
        except Exception:  # noqa: BLE001
            log.exception("Saving config failed")

    def quit(self) -> None:
        if self.preview is not None and self.preview.isVisible():
            self.preview.close()
        self.save_config()
        if self.hotkeys is not None:
            self.hotkeys.stop()
        if self.gamepad is not None:
            self.gamepad.stop()
        self.engine.shutdown()
        self.ctrl.shutdown()
        self.tray.hide()
        self.qapp.quit()


def run(args, splash) -> int:
    """Start the app (called by __main__). `splash` is the start-up picture (ui/splash.py): already
    on screen, it goes away when the panel is there. Nothing here waits for the camera."""
    setup_logging(args.verbose)
    log.info("%s %s starting (python %s, data dir %s)", APP_NAME, __version__, sys.version.split()[0], data_dir())
    qapp = splash.qapp
    qapp.setApplicationName(APP_NAME)
    qapp.setQuitOnLastWindowClosed(False)
    qapp.setStyleSheet(style.QSS)
    lock = QLockFile(str(data_dir() / "instance.lock"))
    lock.setStaleLockTime(0)
    if not lock.tryLock(100):
        splash.close()
        box = QMessageBox(QMessageBox.Information, APP_NAME,
                          f"{APP_NAME} is already running.\n\nLook for its blue camera icon at the bottom right, "
                          "next to the clock (click ^ there if you don't see it).")
        box.setWindowFlag(Qt.WindowStaysOnTopHint)      # never hidden behind OBS
        box.exec()
        return 0
    splash.status("Opening the controls")
    app = App(qapp, args)                               # shows the panel (unless "Start hidden in tray")
    qapp.aboutToQuit.connect(lambda: app.ctrl.shutdown())
    log.info("Controls ready")

    def panel_to_front() -> None:
        if app.panel.isVisible():
            app.panel.raise_()
            if not app.cfg.ui.no_focus_steal:
                app.panel.activateWindow()

    def tell_where() -> None:
        app.tray.showMessage(APP_NAME, "Started, and hidden here as you chose. Click this icon to show the controls.",
                             app.icon, 5000)

    def swap() -> None:
        # Panel first, then close: if the splash goes while it is the active window, Windows
        # gives the focus to some other program instead (measured; also pyinstaller #8338).
        panel_to_front()
        splash.close()

    QTimer.singleShot(50, swap)                         # the panel has painted by now: no empty moment
    QTimer.singleShot(200, tell_where if app.cfg.startup.start_minimized else panel_to_front)
    code = qapp.exec()
    lock.unlock()
    return code
