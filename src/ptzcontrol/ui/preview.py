"""Tracking preview: see what the tracker sees and click a person to follow them."""
from __future__ import annotations

from typing import TYPE_CHECKING, Optional

import cv2
from PySide6.QtCore import QRectF, Qt, Signal
from PySide6.QtGui import QColor, QFont, QImage, QPainter, QPen
from PySide6.QtWidgets import QHBoxLayout, QLabel, QPushButton, QVBoxLayout, QWidget

from . import style

if TYPE_CHECKING:  # pragma: no cover
    from .app import App


class VideoView(QWidget):
    clicked = Signal(float, float)      # normalised
    rightClicked = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setMinimumSize(320, 180)
        self._img: Optional[QImage] = None
        self._snap = None
        self.setCursor(Qt.CrossCursor)

    def set_snapshot(self, snap) -> None:
        self._snap = snap
        if snap.frame is not None:
            rgb = cv2.cvtColor(snap.frame, cv2.COLOR_BGR2RGB)
            h, w = rgb.shape[:2]
            self._img = QImage(rgb.data, w, h, 3 * w, QImage.Format_RGB888).copy()
        self.update()

    def _target_rect(self) -> QRectF:
        if self._img is None:
            return QRectF(self.rect())
        iw, ih = self._img.width(), self._img.height()
        s = min(self.width() / iw, self.height() / ih)
        w, h = iw * s, ih * s
        return QRectF((self.width() - w) / 2, (self.height() - h) / 2, w, h)

    def mousePressEvent(self, e) -> None:
        r = self._target_rect()
        x = (e.position().x() - r.x()) / max(1.0, r.width())
        y = (e.position().y() - r.y()) / max(1.0, r.height())
        if e.button() == Qt.RightButton:
            self.rightClicked.emit()
        elif 0 <= x <= 1 and 0 <= y <= 1:
            self.clicked.emit(x, y)

    def paintEvent(self, _e) -> None:
        p = QPainter(self)
        p.fillRect(self.rect(), QColor("#0b0c0f"))
        r = self._target_rect()
        if self._img is None:
            p.setPen(QColor(style.MUTED))
            msg = "Waiting for video…"
            if self._snap is not None and self._snap.error:
                msg = self._snap.error
            p.drawText(self.rect(), Qt.AlignCenter | Qt.TextWordWrap, msg)
            return
        p.drawImage(r, self._img)
        p.setRenderHint(QPainter.Antialiasing)
        f = QFont(self.font())
        f.setBold(True)
        p.setFont(f)
        snap = self._snap
        for t in (snap.tracks if snap else []):
            x1, y1, x2, y2 = t.box
            rect = QRectF(r.x() + x1 * r.width(), r.y() + y1 * r.height(),
                          (x2 - x1) * r.width(), (y2 - y1) * r.height())
            col = QColor(style.GOOD if t.is_target else "#c8ccd6")
            p.setPen(QPen(col, 3 if t.is_target else 1.4))
            p.setBrush(Qt.NoBrush)
            p.drawRect(rect)
            tag = f"#{t.id}" + ("  FOLLOWING" if t.is_target else "")
            tw = p.fontMetrics().horizontalAdvance(tag) + 8
            p.fillRect(QRectF(rect.x(), rect.y() - 18, tw, 18), col)
            p.setPen(QColor("#0b0c0f"))
            p.drawText(QRectF(rect.x() + 4, rect.y() - 18, tw, 18), Qt.AlignVCenter, tag)
        # dead-zone guide
        p.setPen(QPen(QColor(255, 255, 255, 60), 1, Qt.DashLine))
        p.drawLine(int(r.center().x()), int(r.y()), int(r.center().x()), int(r.bottom()))


class PreviewWindow(QWidget):
    def __init__(self, app: "App"):
        super().__init__(None, Qt.Window | Qt.Tool)
        self.app = app
        self.setWindowTitle("PTZ Tracking Preview")
        self.setStyleSheet(f"background: {style.BG};")
        self.view = VideoView()
        self.view.clicked.connect(self._clicked)
        self.view.rightClicked.connect(app.engine.clear_target)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(6, 6, 6, 6)
        lay.addWidget(self.view, 1)
        bar = QHBoxLayout()
        self.info = QLabel("")
        self.info.setObjectName("Sub")
        bar.addWidget(self.info, 1)
        for text, tip, fn in (("◀ Prev", "Previous person", lambda: app.engine.cycle(-1)),
                              ("Next ▶", "Next person", lambda: app.engine.cycle(1)),
                              ("Release", "Stop following (right-click the video)", app.engine.clear_target)):
            b = QPushButton(text)
            b.setToolTip(tip)
            b.clicked.connect(fn)
            bar.addWidget(b)
        lay.addLayout(bar)
        hint = QLabel("Click a person to follow them • right-click to release • "
                      "green = target, grey = other people")
        hint.setObjectName("Sub")
        lay.addWidget(hint)
        geo = app.cfg.ui.preview_geometry
        if geo and len(geo) == 4:
            self.setGeometry(*geo)
        else:
            self.resize(720, 470)
        app.trackingSnapshot.connect(self.on_snapshot)

    def _clicked(self, x: float, y: float) -> None:
        self.app.engine.select_at(x, y)

    def on_snapshot(self, snap) -> None:
        if not self.isVisible():
            return
        self.view.set_snapshot(snap)
        bits = [f"{snap.fps:.0f} pictures/s" if snap.fps else "", snap.source, snap.detector,
                {"idle": "no target", "locked": f"following #{snap.target_id}",
                 "lost": "target lost - holding"}.get(snap.state, snap.state)]
        self.info.setText("  •  ".join(b for b in bits if b))

    def closeEvent(self, e) -> None:
        g = self.geometry()
        self.app.cfg.ui.preview_geometry = [g.x(), g.y(), g.width(), g.height()]
        self.app.preview_closed()
        super().closeEvent(e)
