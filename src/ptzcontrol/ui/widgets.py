"""Custom controls. All movement widgets follow the same contract:

    vectorChanged(pan, tilt)   emitted on press, on every change, and as a heartbeat
                               (every 100 ms) while held - the controller's watchdog
                               stops the camera if heartbeats stop arriving.
    released()                 emitted exactly once when the pointer is released.
"""
from __future__ import annotations

import math

from PySide6.QtCore import QPointF, QRectF, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QFont, QPainter, QPainterPath, QPen, QRadialGradient
from PySide6.QtWidgets import QPushButton, QSlider, QStyle, QToolButton, QWidget

from . import style

HEARTBEAT_MS = 100


class HoldButton(QToolButton):
    """Press-and-hold button: held() on press + heartbeat, stopped() on release/slide-off."""
    held = Signal()
    stopped = Signal()

    def __init__(self, text: str = "", parent=None):
        super().__init__(parent)
        self.setText(text)
        self.setAutoRepeat(False)
        self.setFocusPolicy(Qt.NoFocus)
        self._timer = QTimer(self)
        self._timer.setInterval(HEARTBEAT_MS)
        self._timer.timeout.connect(self.held.emit)
        self.pressed.connect(self._on_press)
        self.released.connect(self._on_release)

    def _on_press(self) -> None:
        self.held.emit()
        self._timer.start()

    def _on_release(self) -> None:
        if self._timer.isActive():
            self._timer.stop()
            self.stopped.emit()

    def hideEvent(self, e) -> None:  # never leave a move running when hidden
        self._on_release()
        super().hideEvent(e)


class _PadBase(QWidget):
    vectorChanged = Signal(float, float)
    released = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setMinimumSize(120, 120)
        self.setMouseTracking(False)
        self.setFocusPolicy(Qt.NoFocus)
        self._vec = (0.0, 0.0)
        self._down = False
        self._timer = QTimer(self)
        self._timer.setInterval(HEARTBEAT_MS)
        self._timer.timeout.connect(lambda: self._down and self.vectorChanged.emit(*self._vec))

    def _geom(self):
        side = min(self.width(), self.height()) - 6
        c = QPointF(self.width() / 2, self.height() / 2)
        return c, side / 2

    def _end(self) -> None:
        if self._down:
            self._down = False
            self._timer.stop()
            self._vec = (0.0, 0.0)
            self.released.emit()
            self.update()

    def mouseReleaseEvent(self, e) -> None:
        self._end()

    def hideEvent(self, e) -> None:
        self._end()
        super().hideEvent(e)

    def leaveEvent(self, e) -> None:  # pointer grabbed while pressed, but be defensive
        super().leaveEvent(e)


class DPad(_PadBase):
    """8-direction pad. Press anywhere off-centre to move; slide to change direction.
    Centre = Home (click) / long-press to save Home."""
    homeClicked = Signal()
    homeLongPressed = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self._dir = None
        self._home_down = False
        self._home_timer = QTimer(self)
        self._home_timer.setSingleShot(True)
        self._home_timer.setInterval(900)
        self._home_timer.timeout.connect(self._home_long)
        self._home_fired = False
        self.setToolTip("Hold an arrow to move (slide to change direction)\n"
                        "Centre: Home preset - long-press to save the current view as Home")

    def _home_long(self) -> None:
        self._home_fired = True
        self.homeLongPressed.emit()

    def _direction(self, pos: QPointF):
        c, r = self._geom()
        dx, dy = pos.x() - c.x(), pos.y() - c.y()
        d = math.hypot(dx, dy)
        if d < r * 0.28:
            return None
        ang = math.degrees(math.atan2(-dy, dx)) % 360
        sector = int(((ang + 22.5) % 360) // 45)          # 0=E, 1=NE, 2=N ...
        vx = round(math.cos(math.radians(sector * 45)))
        vy = round(math.sin(math.radians(sector * 45)))
        return sector, (float(vx), float(vy))

    def mousePressEvent(self, e) -> None:
        if e.button() != Qt.LeftButton:
            return
        hit = self._direction(e.position())
        if hit is None:
            self._home_down = True
            self._home_fired = False
            self._home_timer.start()
            self.update()
            return
        self._dir, self._vec = hit
        self._down = True
        self._timer.start()
        self.vectorChanged.emit(*self._vec)
        self.update()

    def mouseMoveEvent(self, e) -> None:
        if not self._down:
            return
        hit = self._direction(e.position())
        if hit is None:
            if self._vec != (0.0, 0.0):
                self._vec, self._dir = (0.0, 0.0), None
                self.released.emit()          # slid into the centre = stop
        elif hit[0] != self._dir:
            self._dir, self._vec = hit
            self.vectorChanged.emit(*self._vec)
        self.update()

    def mouseReleaseEvent(self, e) -> None:
        if self._home_down:
            self._home_down = False
            self._home_timer.stop()
            if not self._home_fired:
                self.homeClicked.emit()
            self.update()
            return
        self._dir = None
        self._end()

    def paintEvent(self, _e) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        c, r = self._geom()
        grad = QRadialGradient(c, r)
        grad.setColorAt(0, QColor(style.RAISED))
        grad.setColorAt(1, QColor(style.PANEL))
        p.setPen(QPen(QColor(style.BORDER), 1.5))
        p.setBrush(grad)
        p.drawEllipse(c, r, r)
        # wedges
        for sector in range(8):
            ang = sector * 45
            active = self._down and self._dir == sector
            rad = math.radians(ang)
            dist = r * (0.70 if sector % 2 == 0 else 0.66)
            pt = QPointF(c.x() + math.cos(rad) * dist, c.y() - math.sin(rad) * dist)
            size = r * (0.17 if sector % 2 == 0 else 0.11)
            path = QPainterPath()
            tip = QPointF(pt.x() + math.cos(rad) * size, pt.y() - math.sin(rad) * size)
            left = QPointF(pt.x() + math.cos(rad + 2.3) * size, pt.y() - math.sin(rad + 2.3) * size)
            right = QPointF(pt.x() + math.cos(rad - 2.3) * size, pt.y() - math.sin(rad - 2.3) * size)
            path.moveTo(tip)
            path.lineTo(left)
            path.lineTo(right)
            path.closeSubpath()
            p.setPen(Qt.NoPen)
            p.setBrush(QColor(style.ACCENT if active else (style.TEXT if sector % 2 == 0 else style.MUTED)))
            p.drawPath(path)
        # centre / home
        hr = r * 0.26
        p.setBrush(QColor(style.ACCENT if self._home_down else style.RAISED))
        p.setPen(QPen(QColor(style.BORDER), 1.2))
        p.drawEllipse(c, hr, hr)
        p.setPen(QColor(style.TEXT))
        f = QFont(self.font())
        f.setPointSizeF(max(7.0, hr * 0.38))
        f.setBold(True)
        p.setFont(f)
        p.drawText(QRectF(c.x() - hr, c.y() - hr, 2 * hr, 2 * hr), Qt.AlignCenter, "HOME")


class Joystick(_PadBase):
    """Analog virtual joystick. Distance from centre = speed (with a response curve)."""
    zoomWheel = Signal(int)

    def __init__(self, gamma: float = 1.6, parent=None):
        super().__init__(parent)
        self.gamma = gamma
        self._knob = QPointF(0, 0)
        self.setToolTip("Drag the knob: further = faster. Release to stop.\nMouse wheel: zoom")

    def _update_from(self, pos: QPointF) -> None:
        c, r = self._geom()
        dx, dy = (pos.x() - c.x()) / (r * 0.8), (pos.y() - c.y()) / (r * 0.8)
        m = math.hypot(dx, dy)
        if m > 1:
            dx, dy, m = dx / m, dy / m, 1.0
        self._knob = QPointF(dx, dy)
        if m < 0.08:                         # small dead zone
            vx = vy = 0.0
        else:
            k = (m ** self.gamma) / m
            vx, vy = dx * k, -dy * k
        vec = (round(vx, 3), round(vy, 3))
        if vec != self._vec:
            self._vec = vec
            self.vectorChanged.emit(*vec)
        self.update()

    def mousePressEvent(self, e) -> None:
        if e.button() != Qt.LeftButton:
            return
        self._down = True
        self._timer.start()
        self._update_from(e.position())

    def mouseMoveEvent(self, e) -> None:
        if self._down:
            self._update_from(e.position())

    def mouseReleaseEvent(self, e) -> None:
        self._knob = QPointF(0, 0)
        self._end()

    def wheelEvent(self, e) -> None:
        self.zoomWheel.emit(1 if e.angleDelta().y() > 0 else -1)

    def paintEvent(self, _e) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        c, r = self._geom()
        p.setPen(QPen(QColor(style.BORDER), 1.5))
        p.setBrush(QColor(style.PANEL))
        p.drawEllipse(c, r, r)
        p.setPen(QPen(QColor(style.BORDER), 1, Qt.DashLine))
        p.drawEllipse(c, r * 0.4, r * 0.4)
        p.drawLine(QPointF(c.x() - r, c.y()), QPointF(c.x() + r, c.y()))
        p.drawLine(QPointF(c.x(), c.y() - r), QPointF(c.x(), c.y() + r))
        k = QPointF(c.x() + self._knob.x() * r * 0.8, c.y() + self._knob.y() * r * 0.8)
        kr = r * 0.24
        grad = QRadialGradient(k, kr)
        grad.setColorAt(0, QColor(style.ACCENT if self._down else "#4a5160"))
        grad.setColorAt(1, QColor(style.RAISED))
        p.setPen(QPen(QColor(style.BORDER), 1.5))
        p.setBrush(grad)
        p.drawEllipse(k, kr, kr)


class ZoomSlider(QSlider):
    """The handle = where you want the zoom; the small blue marker = where the lens is right now
    (the lens needs up to ~8 s for its whole range). Press anywhere to grab the handle there."""
    HANDLE = 14                    # px, same as the handle in style.py

    def __init__(self, parent=None):
        super().__init__(Qt.Horizontal, parent)
        self.setFocusPolicy(Qt.NoFocus)
        self._lens = None

    def set_lens(self, value) -> None:
        value = None if value is None else int(value)
        if value != self._lens:
            self._lens = value
            self.update()

    def _value_at(self, x: float) -> int:
        h = self.HANDLE
        return QStyle.sliderValueFromPosition(self.minimum(), self.maximum(), int(round(x - h / 2)),
                                              max(1, self.width() - h))

    def mousePressEvent(self, e) -> None:
        if e.button() != Qt.LeftButton:
            return
        self.setSliderDown(True)
        self.setSliderPosition(self._value_at(e.position().x()))

    def mouseMoveEvent(self, e) -> None:
        if self.isSliderDown():
            self.setSliderPosition(self._value_at(e.position().x()))

    def mouseReleaseEvent(self, e) -> None:
        if e.button() == Qt.LeftButton and self.isSliderDown():
            self.setSliderDown(False)

    def hideEvent(self, e) -> None:
        if self.isSliderDown():
            self.setSliderDown(False)
        super().hideEvent(e)

    def paintEvent(self, e) -> None:
        super().paintEvent(e)
        if self._lens is None or abs(self._lens - self.sliderPosition()) < 0.01 * (self.maximum() - self.minimum()):
            return
        h = self.HANDLE
        x = QStyle.sliderPositionFromValue(self.minimum(), self.maximum(), self._lens,
                                           max(1, self.width() - h)) + h / 2
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        p.setPen(QPen(QColor(style.BG), 1.5))
        p.setBrush(QColor(style.ACCENT))
        p.drawRoundedRect(QRectF(x - 3, self.height() / 2 - 7, 6, 14), 3, 3)


class PresetButton(QPushButton):
    """Click = recall, Ctrl+click or long-press = save, right-click = menu."""
    recall = Signal(int)
    save = Signal(int)
    menuRequested = Signal(int, object)

    def __init__(self, slot: int, parent=None):
        super().__init__(parent)
        self.slot = slot
        self.setObjectName("Preset")
        self.setFocusPolicy(Qt.NoFocus)
        self._long = QTimer(self)
        self._long.setSingleShot(True)
        self._long.setInterval(900)
        self._long.timeout.connect(self._long_press)
        self._fired = False
        self.setContextMenuPolicy(Qt.CustomContextMenu)
        self.customContextMenuRequested.connect(lambda pos: self.menuRequested.emit(self.slot, self.mapToGlobal(pos)))
        self.set_name(None)

    def set_name(self, name) -> None:
        empty = name is None
        self.setText(f"{self.slot}  {name if name else '—'}" if not empty else f"{self.slot}  —")
        self.setProperty("empty", "true" if empty else "false")
        self.setToolTip("Click: recall   •   Ctrl+click or hold: save current view here   •   Right-click: more")
        self.style().unpolish(self)
        self.style().polish(self)

    def _long_press(self) -> None:
        self._fired = True
        self.save.emit(self.slot)

    def mousePressEvent(self, e) -> None:
        if e.button() == Qt.LeftButton:
            self._fired = False
            if e.modifiers() & Qt.ControlModifier:
                self._fired = True
                self.save.emit(self.slot)
            else:
                self._long.start()
        super().mousePressEvent(e)

    def mouseReleaseEvent(self, e) -> None:
        if e.button() == Qt.LeftButton:
            self._long.stop()
            if not self._fired:
                self.recall.emit(self.slot)
        super().mouseReleaseEvent(e)

    def flash(self, ok: bool = True) -> None:
        color = style.GOOD if ok else style.BAD
        self.setStyleSheet(f"QPushButton#Preset {{ border-color: {color}; background: {color}; }}")
        QTimer.singleShot(450, lambda: self.setStyleSheet(""))
