"""Xbox-style gamepad support (XInput, Windows; any XInput controller incl. most USB pads).

Layout
    Left stick        pan / tilt (analog speed)       Right stick ↕   zoom (analog)
    Triggers          focus near (LT) / far (RT)      B               STOP (+ auto off)
    A                 toggle Auto Track               Y               toggle Auto Zoom
    X                 next person                     Back            release target
    D-pad ↑ → ↓ ←     presets 1 2 3 4                 Start           Home (preset 1)
    LB / RB           speed −10 / +10

The pad is polled from a Qt timer (30 ms). Moving a stick leases velocity with
source="gamepad" (heartbeat = polling), centring it releases. Disconnect = release.
``GamepadMapper`` is pure logic so it is unit-tested on any OS.
"""
from __future__ import annotations

import ctypes
import logging
import math
import sys
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Optional

from PySide6.QtCore import QObject, QTimer

from ..camera.base import Axis

if TYPE_CHECKING:  # pragma: no cover
    from .app import App

log = logging.getLogger(__name__)

BTN = {"up": 0x0001, "down": 0x0002, "left": 0x0004, "right": 0x0008, "start": 0x0010, "back": 0x0020,
       "lthumb": 0x0040, "rthumb": 0x0080, "lb": 0x0100, "rb": 0x0200, "a": 0x1000, "b": 0x2000,
       "x": 0x4000, "y": 0x8000}


@dataclass
class PadState:
    buttons: int = 0
    lt: int = 0          # 0..255
    rt: int = 0
    lx: int = 0          # -32768..32767
    ly: int = 0
    rx: int = 0
    ry: int = 0


@dataclass
class PadOutput:
    pan: float = 0.0
    tilt: float = 0.0
    zoom: float = 0.0
    focus: float = 0.0
    pressed: list = field(default_factory=list)   # button names newly pressed this poll


def _stick(x: int, y: int, deadzone: float, gamma: float) -> tuple[float, float]:
    fx, fy = x / 32767.0, y / 32767.0
    m = math.hypot(fx, fy)
    if m < deadzone:
        return 0.0, 0.0
    m2 = min(1.0, (m - deadzone) / (1 - deadzone)) ** gamma
    return max(-1.0, min(1.0, fx / m * m2)), max(-1.0, min(1.0, fy / m * m2))


class GamepadMapper:
    def __init__(self, deadzone: float = 0.18, gamma: float = 1.6):
        self.deadzone = deadzone
        self.gamma = gamma
        self.reset()

    def reset(self) -> None:
        """A newly connected pad (also at app start) moves nothing until every stick and trigger
        has been seen at rest once, and buttons already held then don't count as presses - so a
        drifting stick or a button lying pressed can never move the camera by itself."""
        self._prev_buttons = 0
        self._first = True
        self._armed = False

    def update(self, st: PadState) -> PadOutput:
        out = PadOutput()
        out.pan, out.tilt = _stick(st.lx, st.ly, self.deadzone, self.gamma)
        _zx, out.zoom = _stick(0, st.ry, self.deadzone, self.gamma)
        lt, rt = st.lt / 255.0, st.rt / 255.0
        out.focus = (rt if rt > 0.15 else 0.0) - (lt if lt > 0.15 else 0.0)
        if self._first:
            self._first = False
            self._prev_buttons = st.buttons
        if not self._armed:
            if out.pan or out.tilt or out.zoom or out.focus:
                out.pan = out.tilt = out.zoom = out.focus = 0.0
            else:
                self._armed = True
        new = st.buttons & ~self._prev_buttons
        self._prev_buttons = st.buttons
        out.pressed = [name for name, bit in BTN.items() if new & bit]
        return out


class _XGamepad(ctypes.Structure):
    _fields_ = [("wButtons", ctypes.c_ushort), ("bLeftTrigger", ctypes.c_ubyte), ("bRightTrigger", ctypes.c_ubyte),
                ("sThumbLX", ctypes.c_short), ("sThumbLY", ctypes.c_short),
                ("sThumbRX", ctypes.c_short), ("sThumbRY", ctypes.c_short)]


class _XState(ctypes.Structure):
    _fields_ = [("dwPacketNumber", ctypes.c_ulong), ("Gamepad", _XGamepad)]


class XInputReader:
    def __init__(self):
        self._dll = None
        if sys.platform == "win32":
            for name in ("xinput1_4", "xinput1_3", "xinput9_1_0"):
                try:
                    self._dll = ctypes.WinDLL(name)
                    break
                except OSError:
                    continue
        self.index: Optional[int] = None

    @property
    def available(self) -> bool:
        return self._dll is not None

    def _get(self, idx: int) -> Optional[PadState]:
        s = _XState()
        if self._dll.XInputGetState(idx, ctypes.byref(s)) != 0:
            return None
        g = s.Gamepad
        return PadState(g.wButtons, g.bLeftTrigger, g.bRightTrigger, g.sThumbLX, g.sThumbLY, g.sThumbRX, g.sThumbRY)

    def find(self) -> Optional[int]:
        for i in range(4):
            if self._get(i) is not None:
                self.index = i
                return i
        self.index = None
        return None

    def read(self) -> Optional[PadState]:
        if self._dll is None or self.index is None:
            return None
        st = self._get(self.index)
        if st is None:
            self.index = None
        return st


class GamepadController(QObject):
    def __init__(self, app: "App"):
        super().__init__()
        self.app = app
        self.reader = XInputReader()
        self.mapper = GamepadMapper(gamma=app.cfg.motion.joystick_gamma)
        self._timer = QTimer(self)
        self._timer.setInterval(30)
        self._timer.timeout.connect(self._poll)
        self._search = QTimer(self)
        self._search.setInterval(2000)
        self._search.timeout.connect(self._find)
        self._active = {Axis.PAN: False, Axis.TILT: False, Axis.ZOOM: False, Axis.FOCUS: False}

    def start(self) -> bool:
        if not self.reader.available:
            return False
        self._find()
        self._search.start()
        return True

    def stop(self) -> None:
        self._timer.stop()
        self._search.stop()
        self.app.ctrl.release(source="gamepad")

    def _find(self) -> None:
        if self.reader.index is not None:
            return
        if self.reader.find() is not None:
            self.mapper.reset()
            log.info("Gamepad connected (XInput #%d)", self.reader.index)
            self.app.panel.show_status("🎮 Gamepad connected")
            self._timer.start()

    def _poll(self) -> None:
        st = self.reader.read()
        if st is None:
            self._timer.stop()
            self.app.ctrl.release(source="gamepad")
            self._active = {k: False for k in self._active}
            self.app.panel.show_status("Gamepad disconnected")
            return
        out = self.mapper.update(st)
        ctrl = self.app.ctrl
        for axis, v in ((Axis.PAN, out.pan), (Axis.TILT, out.tilt), (Axis.ZOOM, out.zoom), (Axis.FOCUS, out.focus)):
            if v != 0.0:
                if axis == Axis.FOCUS and self.app.panel.chk_af.isChecked():
                    self.app.panel.chk_af.setChecked(False)
                ctrl.set_velocity(axis, v, "gamepad", ttl=0.3)
                self._active[axis] = True
            elif self._active[axis]:
                ctrl.release(axis, "gamepad")
                self._active[axis] = False
        for b in out.pressed:
            self._button(b)

    def _button(self, b: str) -> None:
        app = self.app
        if b == "b":
            app.stop_all()
        elif b == "a":
            app.panel.chk_track.toggle()
        elif b == "y":
            app.panel.chk_zoom.toggle()
        elif b == "x":
            app.engine.cycle(1)
        elif b == "back":
            app.engine.clear_target()
        elif b == "start":
            app.recall_preset(1)
        elif b in ("up", "right", "down", "left"):
            app.recall_preset({"up": 1, "right": 2, "down": 3, "left": 4}[b])
        elif b in ("lb", "rb"):
            sp = app.panel.speed
            sp.setValue(max(1, min(100, sp.value() + (10 if b == "rb" else -10))))
