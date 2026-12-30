"""The floating, always-on-top control panel."""
from __future__ import annotations

import time
from typing import TYPE_CHECKING, Optional

from PySide6.QtCore import QPoint, Qt, QTimer
from PySide6.QtGui import QKeySequence
from PySide6.QtWidgets import (QFrame, QGridLayout, QHBoxLayout, QLabel, QPushButton, QSizeGrip,
                               QSizePolicy, QSlider, QStackedWidget, QToolButton, QVBoxLayout, QWidget)

from ..camera.base import Axis
from . import style
from .widgets import DPad, HoldButton, Joystick, PresetButton, ZoomSlider

if TYPE_CHECKING:  # pragma: no cover
    from .app import App

ARROWS = {Qt.Key_Left: (-1, 0), Qt.Key_Right: (1, 0), Qt.Key_Up: (0, 1), Qt.Key_Down: (0, -1)}
ZOOM_KEYS = {Qt.Key_PageUp: 1, Qt.Key_PageDown: -1, Qt.Key_Plus: 1, Qt.Key_Equal: 1, Qt.Key_Minus: -1}


def _section() -> tuple[QFrame, QVBoxLayout]:
    f = QFrame()
    f.setObjectName("Section")
    lay = QVBoxLayout(f)
    lay.setContentsMargins(8, 7, 8, 7)
    lay.setSpacing(6)
    return f, lay


def _caption(text: str) -> QLabel:
    lab = QLabel(text)
    lab.setObjectName("Caption")
    return lab


class FloatingPanel(QWidget):
    def __init__(self, app: "App"):
        super().__init__(None)
        self.app = app
        self.cfg = app.cfg
        self._drag: Optional[QPoint] = None
        self._keys: set = set()
        self._zoom_key = 0
        self._zoom_goal: Optional[int] = None      # where the slider sent the zoom (the lens is on its way)
        self._zoom_goal_t = 0.0
        self._zoom_sent: Optional[int] = None
        self._presets: dict[int, PresetButton] = {}
        self.setObjectName("PanelRoot")
        self.setWindowTitle("PTZ Controller")
        self.setAttribute(Qt.WA_TranslucentBackground)
        self.apply_window_flags()
        self._build()
        self._key_timer = QTimer(self)
        self._key_timer.setInterval(100)
        self._key_timer.timeout.connect(self._key_heartbeat)
        self._zoom_throttle = QTimer(self)
        self._zoom_throttle.setSingleShot(True)
        self._zoom_throttle.setInterval(120)     # slider is live: the newest position, ~8x per second
        self._zoom_throttle.timeout.connect(self._send_zoom_slider)
        self._size_timer = QTimer(self)
        self._size_timer.setSingleShot(True)
        self._size_timer.setInterval(600)
        self._size_timer.timeout.connect(self._save_size)
        app.cameraState.connect(self.on_camera_state)
        app.trackingSnapshot.connect(self.on_tracking)
        app.presetsChanged.connect(self.refresh_presets)
        self.refresh_presets()
        self.set_pad_mode(self.cfg.ui.pad_mode)
        self.set_compact(self.cfg.ui.compact)
        self.setWindowOpacity(self.cfg.ui.idle_opacity)

    # ------------------------------------------------------------------ window behaviour
    def apply_window_flags(self) -> None:
        flags = Qt.Window | Qt.FramelessWindowHint | Qt.Tool
        if self.cfg.ui.always_on_top:
            flags |= Qt.WindowStaysOnTopHint
        if self.cfg.ui.no_focus_steal:
            flags |= Qt.WindowDoesNotAcceptFocus
        visible = self.isVisible()
        self.setWindowFlags(flags)
        if visible:
            self.show()

    def enterEvent(self, e) -> None:
        self.setWindowOpacity(self.cfg.ui.opacity)
        super().enterEvent(e)

    def leaveEvent(self, e) -> None:
        if not self.app.ctrl.state.moving:
            self.setWindowOpacity(self.cfg.ui.idle_opacity)
        super().leaveEvent(e)

    def _header_press(self, e) -> None:
        if e.button() == Qt.LeftButton:
            self._drag = e.globalPosition().toPoint() - self.frameGeometry().topLeft()

    def _header_move(self, e) -> None:
        if self._drag is not None and e.buttons() & Qt.LeftButton:
            self.move(e.globalPosition().toPoint() - self._drag)

    def _header_release(self, _e) -> None:
        if self._drag is not None:
            self._drag = None
            self.cfg.ui.position = [self.x(), self.y()]
            self.app.save_config()

    def changeEvent(self, e) -> None:
        # Safety: losing activation (e.g. Alt+Tab while holding an arrow key) stops key moves.
        if e.type() == e.Type.ActivationChange and not self.isActiveWindow() and self._keys:
            self._keys.clear()
            self._key_timer.stop()
            self.app.ctrl.release(source="key")
        super().changeEvent(e)

    # ------------------------------------------------------------------ layout
    def _build(self) -> None:
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        root = self.root = QFrame()
        root.setObjectName("Panel")
        outer.addWidget(root)
        lay = QVBoxLayout(root)
        lay.setContentsMargins(10, 8, 10, 10)
        lay.setSpacing(8)

        # header ----------------------------------------------------------
        header = self.header = QWidget()
        header.setObjectName("Header")
        hl = QHBoxLayout(header)
        hl.setContentsMargins(2, 0, 0, 0)
        hl.setSpacing(4)
        self.dot = QLabel("●")
        self.dot.setStyleSheet(f"color: {style.BAD}; font-size: 14px;")
        titles = QVBoxLayout()
        titles.setSpacing(0)
        self.title = QLabel("PTZ Controller")
        self.title.setObjectName("Title")
        self.sub = QLabel("Connecting…")
        self.sub.setObjectName("Sub")
        titles.addWidget(self.title)
        titles.addWidget(self.sub)
        hl.addWidget(self.dot)
        hl.addLayout(titles, 1)

        def flat(text, tip, slot, checkable=False):
            b = QToolButton()
            b.setObjectName("Flat")
            b.setText(text)
            b.setToolTip(tip)
            b.setCheckable(checkable)
            b.setFocusPolicy(Qt.NoFocus)
            b.clicked.connect(slot)
            hl.addWidget(b)
            return b

        btn_help = flat("?", "Quick guide: how to use PTZ Controller", self.app.show_help)
        self.btn_mode = flat("◎", "Switch between D-pad and joystick", self.toggle_pad_mode)
        self.btn_preview = flat("▣", "Tracking preview (click a person to follow them)", self.app.toggle_preview, True)
        flat("⚙", "Settings", self.app.open_settings)
        self.btn_compact = flat("▾", "Compact mode", self.toggle_compact)
        flat("✕", "Hide to tray (the app keeps running)", self.app.hide_panel)
        btn_quit = flat("⏻", "Quit PTZ Controller", self.app.quit)
        self._full_only = [btn_help, self.btn_preview, btn_quit]      # header buttons hidden in compact
        for lab in (self.title, self.sub):                            # texts never force the window wider
            lab.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        for w in (header, self.title, self.sub, self.dot):
            w.mousePressEvent = self._header_press
            w.mouseMoveEvent = self._header_move
            w.mouseReleaseEvent = self._header_release
        header.mouseDoubleClickEvent = lambda e: self.toggle_compact()
        lay.addWidget(header)

        # pad -------------------------------------------------------------
        self.pad_section, pl = _section()
        self.pads = QStackedWidget()
        self.dpad = DPad()
        self.joy = Joystick(self.cfg.motion.joystick_gamma)
        # D-pad: click = one small step, hold = move. Joystick: analog, moves at once.
        self.dpad.vectorChanged.connect(lambda p, t: self.app.ctrl.move(p, t, source="ui", tap=True))
        self.joy.vectorChanged.connect(lambda p, t: self.app.ctrl.move(p, t, source="ui"))
        for pad in (self.dpad, self.joy):
            pad.released.connect(self._pad_released)
            self.pads.addWidget(pad)
        self.dpad.homeClicked.connect(lambda: self.app.recall_preset(1))
        self.dpad.homeLongPressed.connect(lambda: self.app.save_preset(1))
        self.joy.zoomWheel.connect(self._wheel_zoom)
        pl.addWidget(self.pads, 1)
        speed_row = QHBoxLayout()
        self.speed_cap = _caption("Speed")
        speed_row.addWidget(self.speed_cap)
        self.speed = QSlider(Qt.Horizontal)
        self.speed.setMinimumWidth(50)
        self.speed.setRange(1, 100)
        self.speed.setValue(self.cfg.motion.speed)
        self.speed.setFocusPolicy(Qt.NoFocus)
        self.speed_lbl = QLabel(str(self.cfg.motion.speed))
        self.speed_lbl.setFixedWidth(26)
        self.speed.valueChanged.connect(self._speed_changed)
        speed_row.addWidget(self.speed, 1)
        speed_row.addWidget(self.speed_lbl)
        pl.addLayout(speed_row)
        lay.addWidget(self.pad_section, 1)

        # zoom (also in compact mode) --------------------------------------
        self.zoom_section, zl = _section()
        zrow = QHBoxLayout()
        self.zoom_cap = _caption("Zoom")
        self.zoom_cap.setFixedWidth(58)              # room for "Zoom 10.0×": the slider doesn't jump
        zrow.addWidget(self.zoom_cap)
        self.zoom_out = HoldButton("−")
        self.zoom_in = HoldButton("+")
        for b, d in ((self.zoom_out, -1), (self.zoom_in, 1)):
            b.setFixedWidth(30)
            # click = one small zoom step, hold = keep zooming
            b.held.connect(lambda d=d: self._zoom_button(d))
            b.stopped.connect(lambda: self.app.ctrl.release(Axis.ZOOM, "ui"))
        self.zoom_slider = ZoomSlider()
        self.zoom_slider.setMinimumWidth(50)
        self.zoom_slider.actionTriggered.connect(self._zoom_slider_moved)     # drag, wheel
        self.zoom_slider.sliderMoved.connect(self._zoom_slider_moved)
        self.zoom_slider.sliderReleased.connect(self._zoom_released)
        self.zoom_slider.setToolTip("Drag: the camera starts zooming right away and goes to exactly that point\n"
                                    "(the smoothest way to zoom). The blue marker shows where the lens is now:\n"
                                    "the camera needs up to 8 seconds from one end to the other.")
        why = "It rests about half a second after you let go."
        self.zoom_out.setToolTip("Click: zoom out one small step.  Hold: keep zooming out (wider).\n" + why)
        self.zoom_in.setToolTip("Click: zoom in one small step.  Hold: keep zooming in (closer).\n" + why)
        zrow.addWidget(self.zoom_out)
        zrow.addWidget(self.zoom_slider, 1)
        zrow.addWidget(self.zoom_in)
        zl.addLayout(zrow)
        lay.addWidget(self.zoom_section)

        # focus ---------------------------------------------------------------
        self.zf_section, fl = _section()
        frow = QHBoxLayout()
        frow.addWidget(_caption("Focus"))
        self.focus_near = HoldButton("Near")
        self.focus_far = HoldButton("Far")
        for b, d in ((self.focus_near, -1), (self.focus_far, 1)):
            b.held.connect(lambda d=d: self._manual_focus(d))
            b.stopped.connect(lambda: self.app.ctrl.release(Axis.FOCUS, "ui"))
            frow.addWidget(b, 1)
        fl.addLayout(frow)
        lay.addWidget(self.zf_section)

        # automation toggles ---------------------------------------------
        self.auto_section, al = _section()
        trow = QHBoxLayout()
        self.chk_track = QPushButton("Auto Track")
        self.chk_zoom = QPushButton("Auto Zoom")
        self.chk_af = QPushButton("Auto Focus")
        for b, tip in ((self.chk_track, "Follow a person automatically (T).\nThe app watches the camera picture "
                                        "through OBS — one camera, no second camera needed.\nPick who to follow: open "
                                        "▣ preview and click the person, or use ◀ ▶."),
                       (self.chk_zoom, "Keep the followed person framed at the shot size set in\n"
                                       "Settings › Auto Track (Z)"),
                       (self.chk_af, "Camera autofocus (F)")):
            b.setCheckable(True)
            b.setFocusPolicy(Qt.NoFocus)
            b.setToolTip(tip)
            trow.addWidget(b, 1)
        self.chk_track.toggled.connect(self.app.set_tracking)
        self.chk_zoom.toggled.connect(self.app.set_auto_zoom)
        self.chk_af.toggled.connect(self.app.set_autofocus)
        al.addLayout(trow)
        tg = QHBoxLayout()
        self.target_lbl = QLabel("Target: none")
        self.target_lbl.setObjectName("Caption")
        tg.addWidget(self.target_lbl, 1)
        for text, tip, fn in (("◀", "Previous person (Shift+Tab)", lambda: self.app.engine.cycle(-1)),
                              ("▶", "Next person (Tab)", lambda: self.app.engine.cycle(1)),
                              ("✕", "Release target (Backspace)", self.app.engine.clear_target)):
            b = QToolButton()
            b.setObjectName("Flat")
            b.setText(text)
            b.setToolTip(tip)
            b.setFocusPolicy(Qt.NoFocus)
            b.clicked.connect(fn)
            tg.addWidget(b)
        al.addLayout(tg)
        self.notice = QLabel("")
        self.notice.setObjectName("Notice")
        self.notice.setWordWrap(True)
        self.notice.setTextInteractionFlags(Qt.TextSelectableByMouse)
        self.notice.setVisible(False)
        al.addWidget(self.notice)
        lay.addWidget(self.auto_section)

        # presets -----------------------------------------------------------
        self.preset_section, prl = _section()
        pcap = _caption("Presets  (click: go • hold or Ctrl+click: save)")
        pcap.setToolTip("Click a preset to move there. Hold it (or Ctrl+click) to save the current view.\n"
                        "Right-click for rename / clear. On the PTZ Pro 2 presets are stored inside the\n"
                        "camera, so they return exactly (presets 1–3 are also the IR remote's buttons).")
        prl.addWidget(pcap)
        self.preset_grid = QGridLayout()
        self.preset_grid.setSpacing(5)
        prl.addLayout(self.preset_grid)
        lay.addWidget(self.preset_section)
        self._build_presets()

        # stop + status -------------------------------------------------------
        self.btn_stop = QPushButton("STOP")
        self.btn_stop.setObjectName("Stop")
        self.btn_stop.setFocusPolicy(Qt.NoFocus)
        self.btn_stop.setToolTip("Stop all motion and auto-tracking movement (Space / Esc)")
        self.btn_stop.pressed.connect(self.app.stop_all)
        lay.addWidget(self.btn_stop)
        bottom = QHBoxLayout()
        bottom.setContentsMargins(0, 0, 0, 0)
        self.status = QLabel("")
        self.status.setObjectName("Sub")
        self.status.setWordWrap(True)
        self.status.setTextInteractionFlags(Qt.TextSelectableByMouse)
        bottom.addWidget(self.status, 1)
        grip = QSizeGrip(root)
        grip.setToolTip("Drag to resize")
        bottom.addWidget(grip, 0, Qt.AlignBottom | Qt.AlignRight)
        lay.addLayout(bottom)

    def _build_presets(self) -> None:
        while self.preset_grid.count():
            item = self.preset_grid.takeAt(0)
            if item.widget():
                item.widget().deleteLater()
        self._presets.clear()
        n = max(1, min(12, self.cfg.ui.preset_slots))
        for i in range(n):
            slot = i + 1
            b = PresetButton(slot)
            b.recall.connect(self.app.recall_preset)
            b.save.connect(self.app.save_preset)
            b.menuRequested.connect(self.app.preset_menu)
            self.preset_grid.addWidget(b, i // 3, i % 3)
            self._presets[slot] = b

    # ------------------------------------------------------------------ pad & keys
    def set_pad_mode(self, mode: str) -> None:
        self.pads.setCurrentWidget(self.joy if mode == "joystick" else self.dpad)
        self.btn_mode.setText("✚" if mode == "joystick" else "◎")
        self.cfg.ui.pad_mode = mode

    def toggle_pad_mode(self) -> None:
        self.app.ctrl.release(source="ui")
        self.set_pad_mode("dpad" if self.cfg.ui.pad_mode == "joystick" else "joystick")
        self.app.save_config()

    def set_compact(self, on: bool) -> None:
        """Compact = the top half in a much smaller window: pad, Step/Speed, zoom and STOP. Focus,
        Auto Track and presets are hidden (still on their keys: T, Z, F, 1-9). Each mode keeps its
        own window size."""
        if self._size_timer.isActive():              # remember the size of the mode we leave
            self._size_timer.stop()
            self._save_size()
        for w in (self.zf_section, self.auto_section, self.preset_section, *self._full_only):
            w.setVisible(not on)
        self.btn_compact.setText("▸" if on else "▾")
        self.btn_compact.setToolTip("Show everything (focus, Auto Track, presets)" if on else
                                    "Compact: only the pad, step, zoom and STOP")
        self.cfg.ui.compact = on
        self._show_notice()
        self.zoom_cap.setFixedWidth(34 if on else 58)      # compact: just "3.4×", longer slider
        self._zoom_text(getattr(self, "_zoom_now", ""))
        self.status.setWordWrap(not on)              # one line in compact: messages must not grow it
        self.status.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        self.setMinimumSize(0, 0)
        for w in (self.header, self.root, self):     # hidden rows count out of the size at once
            w.layout().invalidate()
            w.layout().activate()
        least = self.minimumSizeHint()
        self.setMinimumWidth(least.width() if on else least.width() + 70)     # + room for the title
        saved = self.cfg.ui.compact_size if on else self.cfg.ui.size
        want = saved if saved and len(saved) == 2 else \
            ((least.width(), least.height()) if on else (340, 600))
        self.resize(max(self.minimumWidth(), int(want[0])), max(least.height(), int(want[1])))
        self._keep_on_screen()

    def _keep_on_screen(self) -> None:
        """Growing back from compact near a screen edge must not push STOP or presets off screen."""
        scr = self.screen()
        if not self.isVisible() or scr is None:
            return
        g = scr.availableGeometry()
        x = max(g.left(), min(self.x(), g.right() - self.width()))
        y = max(g.top(), min(self.y(), g.bottom() - self.height()))
        if (x, y) != (self.x(), self.y()):
            self.move(x, y)

    def resizeEvent(self, e) -> None:
        super().resizeEvent(e)
        if self.isVisible():
            self._size_timer.start()

    def _save_size(self) -> None:
        size = [self.width(), self.height()]
        if self.cfg.ui.compact:
            self.cfg.ui.compact_size = size
        else:
            self.cfg.ui.size = size
        self.app.save_config_later()

    def toggle_compact(self) -> None:
        self.set_compact(not self.cfg.ui.compact)
        self.app.save_config()

    def _pad_released(self) -> None:
        self.app.ctrl.release(Axis.PAN, "ui")
        self.app.ctrl.release(Axis.TILT, "ui")

    def _speed_changed(self, v: int) -> None:
        self.cfg.motion.speed = v
        self.speed_lbl.setText(str(v))
        self.app.save_config_later()

    def _zoom_button(self, d: int) -> None:
        self._zoom_goal = None                        # the handle follows the lens again
        self.app.ctrl.set_velocity(Axis.ZOOM, d, "ui", tap=True)

    def _wheel_zoom(self, d: int) -> None:
        self._zoom_goal = None
        self.app.ctrl.tap(Axis.ZOOM, d, "ui")         # one wheel notch = one zoom click step

    def _manual_focus(self, d: int) -> None:
        if self.chk_af.isChecked():
            self.chk_af.setChecked(False)          # manual focus implies AF off
        self.app.ctrl.set_velocity(Axis.FOCUS, d, "ui")

    def _zoom_slider_moved(self, _action: int = 0) -> None:
        """Live: the camera starts towards the newest slider position while you are still dragging."""
        self._zoom_goal = self.zoom_slider.sliderPosition()
        self._zoom_goal_t = time.monotonic()
        if not self._zoom_throttle.isActive():
            self._zoom_throttle.start()

    def _zoom_released(self) -> None:
        self._zoom_goal = self.zoom_slider.value()
        self._zoom_throttle.stop()
        self._send_zoom_slider()

    def _send_zoom_slider(self) -> None:
        if self._zoom_goal is None:
            return
        self._zoom_goal_t = time.monotonic()
        if self._zoom_goal != self._zoom_sent or self.app.ctrl.state.zoom_target != self._zoom_goal:
            self._zoom_sent = self._zoom_goal
            self.app.ctrl.set_absolute(Axis.ZOOM, self._zoom_goal)

    def drop_zoom_goal(self) -> None:
        """STOP or a preset: whatever the slider wanted is over, also if it is still being dragged."""
        self._zoom_throttle.stop()
        self._zoom_goal = self._zoom_sent = None
        if self.zoom_slider.isSliderDown():
            self.zoom_slider.blockSignals(True)
            self.zoom_slider.setSliderDown(False)
            self.zoom_slider.blockSignals(False)

    def _show_zoom(self, st, zr) -> None:
        """Handle = the goal while a slider zoom is under way, otherwise the lens itself."""
        z = st.positions.get(Axis.ZOOM) if st.positions else None
        if z is None:
            return
        if self._zoom_goal is not None and not self.zoom_slider.isSliderDown() \
                and time.monotonic() - self._zoom_goal_t > 0.6:
            elsewhere = st.zoom_target is not None and abs(st.zoom_target - self._zoom_goal) > 2
            if elsewhere or abs(z - self._zoom_goal) <= 2:      # arrived, or a preset/STOP took over
                self._zoom_goal = None
        if self._zoom_goal is None:
            self.zoom_slider.blockSignals(True)
            self.zoom_slider.setValue(int(z))
            self.zoom_slider.blockSignals(False)
        self.zoom_slider.set_lens(z)
        self._zoom_text(f"{z / zr.min:.1f}×" if zr.min > 0 else
                        f"{100 * (z - zr.min) / max(1, zr.span):.0f}%")

    def _zoom_text(self, now: str) -> None:
        self._zoom_now = now
        self.zoom_cap.setText(now if now and self.cfg.ui.compact else f"Zoom {now}".strip())

    def focusNextPrevChild(self, _next: bool) -> bool:   # we use Tab for target cycling
        return False

    def keyPressEvent(self, e) -> None:
        k = e.key()
        if e.isAutoRepeat():
            return
        mods = e.modifiers()
        if k in ARROWS:
            self._keys.add(k)
            self._key_heartbeat()
            self._key_timer.start()
        elif k in ZOOM_KEYS:
            self._zoom_key = ZOOM_KEYS[k]
            self._key_heartbeat()
            self._key_timer.start()
        elif k in (Qt.Key_Space, Qt.Key_Escape):
            self.app.stop_all()
        elif Qt.Key_1 <= k <= Qt.Key_9:
            slot = k - Qt.Key_0
            if mods & Qt.ControlModifier:
                self.app.save_preset(slot)
            else:
                self.app.recall_preset(slot)
        elif k == Qt.Key_T:
            self.chk_track.toggle()
        elif k == Qt.Key_Z:
            self.chk_zoom.toggle()
        elif k == Qt.Key_F:
            self.chk_af.toggle()
        elif k == Qt.Key_H:
            self.app.recall_preset(1)
        elif k == Qt.Key_Tab:
            self.app.engine.cycle(1)
        elif k == Qt.Key_Backtab:
            self.app.engine.cycle(-1)
        elif k == Qt.Key_Backspace:
            self.app.engine.clear_target()
        elif e.matches(QKeySequence.Preferences) or (k == Qt.Key_Comma and mods & Qt.ControlModifier):
            self.app.open_settings()
        else:
            super().keyPressEvent(e)

    def keyReleaseEvent(self, e) -> None:
        if e.isAutoRepeat():
            return
        k = e.key()
        if k in ARROWS:
            self._keys.discard(k)
            if not self._keys:
                self.app.ctrl.release(Axis.PAN, "key")
                self.app.ctrl.release(Axis.TILT, "key")
            self._key_heartbeat()
        elif k in ZOOM_KEYS:
            self._zoom_key = 0
            self.app.ctrl.release(Axis.ZOOM, "key")
        if not self._keys and not self._zoom_key:
            self._key_timer.stop()

    def _key_heartbeat(self) -> None:
        if self._keys:
            pan = sum(ARROWS[k][0] for k in self._keys)
            tilt = sum(ARROWS[k][1] for k in self._keys)
            self.app.ctrl.move(max(-1, min(1, pan)), max(-1, min(1, tilt)), source="key", tap=True)
        if self._zoom_key:
            self._zoom_goal = None
            self.app.ctrl.set_velocity(Axis.ZOOM, self._zoom_key, "key", tap=True)

    # ------------------------------------------------------------------ state updates
    def on_camera_state(self, st) -> None:
        if st.connected:
            self.dot.setStyleSheet(f"color: {style.GOOD}; font-size: 14px;")
            self.title.setText(st.name or st.model)
            self.title.setToolTip(st.model)
            modes = st.modes or {}
            self.sub.setText("Moving" if st.moving else "Ready")
            self.sub.setToolTip("Control modes: " + ", ".join(f"{a.value} {m}" for a, m in modes.items() if m))
        else:
            self.dot.setStyleSheet(f"color: {style.BAD}; font-size: 14px;")
            self.title.setText("No camera")
            self.sub.setText("Not connected" if st.error else "Searching…")
            self.sub.setToolTip(st.error or "")
        self._camera_notice = "" if st.connected else (st.error or "")
        self._show_notice()
        single = st.connected and self.app.ctrl.single_speed(Axis.PAN)
        if single != getattr(self, "_single_speed", None):
            self._single_speed = single
            self.speed_cap.setText("Step" if single else "Speed")
            tip = ("How far ONE CLICK on an arrow moves.  1 = the smallest step the camera can make\n"
                   "(recommended for fine framing), 100 = a big step.\n"
                   "Holding an arrow always moves at the camera's one fixed speed — the PTZ Pro 2\n"
                   "has no speed control (it slows down by itself when zoomed in).") \
                if single else "Pan/tilt speed while you hold a direction"
            for w in (self.speed_cap, self.speed, self.speed_lbl):
                w.setToolTip(tip)
        caps = st.caps
        zr = caps.absolute.get(Axis.ZOOM) if caps else None
        self.zoom_slider.setVisible(zr is not None)
        if zr is not None:
            if (self.zoom_slider.minimum(), self.zoom_slider.maximum()) != (zr.min, zr.max):
                self.zoom_slider.setRange(zr.min, zr.max)
            self._show_zoom(st, zr)
        can = lambda ax: bool(caps) and (ax in caps.absolute or ax in caps.relative)  # noqa: E731
        self.zoom_in.setEnabled(can(Axis.ZOOM))
        self.zoom_out.setEnabled(can(Axis.ZOOM))
        self.focus_near.setEnabled(can(Axis.FOCUS))
        self.focus_far.setEnabled(can(Axis.FOCUS))
        if st.autofocus is not None and self.chk_af.isChecked() != st.autofocus:
            self.chk_af.blockSignals(True)
            self.chk_af.setChecked(st.autofocus)
            self.chk_af.blockSignals(False)

    def _show_notice(self) -> None:
        text = getattr(self, "_camera_notice", "") or getattr(self, "_track_notice", "")
        self.notice.setText(("⚠ " + text) if text else "")
        self.notice.setVisible(bool(text) and not self.cfg.ui.compact)

    def on_tracking(self, snap) -> None:
        self._track_notice = snap.error or ""
        self._show_notice()
        if snap.error and not snap.tracks:
            self.target_lbl.setText("Target: none")
            return
        n = len(snap.tracks)
        if snap.target_id is None:
            self.target_lbl.setText(f"Target: none • {n} people")
        else:
            st = {"locked": "following", "lost": "LOST - holding"}.get(snap.state, snap.state)
            self.target_lbl.setText(f"Target #{snap.target_id} {st} • {n} people")

    def set_toggles(self, track: bool, zoom: bool) -> None:
        for b, v in ((self.chk_track, track), (self.chk_zoom, zoom)):
            b.blockSignals(True)
            b.setChecked(v)
            b.blockSignals(False)

    def refresh_presets(self) -> None:
        if len(self._presets) != max(1, min(12, self.cfg.ui.preset_slots)):
            self._build_presets()
        presets = self.app.current_presets()
        for slot, b in self._presets.items():
            p = presets.get(str(slot))
            b.set_name(None if p is None else (p.get("name") or ("Home" if slot == 1 else f"Preset {slot}")))

    def flash_preset(self, slot: int, ok: bool = True) -> None:
        b = self._presets.get(slot)
        if b:
            b.flash(ok)

    def show_status(self, text: str, ms: int = 4000) -> None:
        self.status.setText(text)
        self.status.setToolTip(text)
        if ms:
            QTimer.singleShot(ms, lambda: self.status.text() == text and self.status.setText(""))
