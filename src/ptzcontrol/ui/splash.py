"""Start-up picture: something on screen the moment the app is clicked, until the panel appears.

Two ways, one look:
* PTZController.exe shows assets/splash.png by itself, before Python even runs (PyInstaller's
  splash, see packaging/ptzcontrol.spec). It is drawn by its own thread, so it keeps moving while
  big files load. Here we only change its text and close it.
* Running from source (or if the exe's own splash did not start) a Qt window draws the same picture.

Keep this module light (PySide6 + style only): it runs before every heavy import.
It knows nothing about the camera and must never hold up or stop the app: errors are swallowed.
"""
from __future__ import annotations

import logging
import sys
import threading
import time

from PySide6.QtCore import QPoint, QPointF, QRect, QRectF, QSize, Qt
from PySide6.QtGui import QColor, QFont, QImage, QPainter, QPen, QPixmap
from PySide6.QtWidgets import QApplication, QWidget

from .. import APP_NAME, __version__
from . import style

log = logging.getLogger(__name__)

# The picture, in its own pixels. packaging/ptzcontrol.spec repeats the TEXT_* values (a test compares them).
WIDTH, HEIGHT = 600, 340        # PyInstaller allows at most 760 x 480
TEXT_POS = (40, 306)            # lower left corner of the status text
TEXT_PX = 17                    # status text height in pixels
TEXT_COLOR = "#e0e0e0"
QT_SCALE = 0.8                  # Qt window size (at 125 % Windows scaling: as big as the exe's)

STILL_LOADING_S = 6.0           # one stage takes longer than this: say that slow first starts are normal
STILL_LOADING = "Still loading. The first start can take a little longer"


# ---------------------------------------------------------------------- the picture
def _font(px: int, weight: QFont.Weight = QFont.Weight.Normal) -> QFont:
    f = QFont("Segoe UI")
    f.setPixelSize(px)
    f.setWeight(weight)
    return f


def _paint_camera(p: QPainter, x: float, y: float, size: float) -> None:
    """The app icon (same shapes as make_icon() in app.py, which is drawn on a 64 x 64 grid)."""
    p.save()
    p.translate(x, y)
    p.scale(size / 64, size / 64)
    p.setPen(Qt.NoPen)
    p.setBrush(QColor(style.ACCENT))
    p.drawRoundedRect(QRectF(6, 20, 52, 34), 9, 9)
    p.drawRoundedRect(QRectF(22, 8, 20, 14), 4, 4)
    p.setBrush(QColor(style.BG))
    p.drawEllipse(QPointF(32, 37), 12, 12)
    p.setBrush(QColor("#9cc3ff"))
    p.drawEllipse(QPointF(32, 37), 6, 6)
    p.restore()


def paint_splash(p: QPainter) -> None:
    """Everything except the status text. No transparency: the exe's splash can't show it."""
    p.setRenderHint(QPainter.Antialiasing)
    p.setRenderHint(QPainter.TextAntialiasing)
    p.fillRect(0, 0, WIDTH, HEIGHT, QColor(style.BG))
    p.fillRect(0, 258, WIDTH, HEIGHT - 258, QColor(style.PANEL))        # band behind the status text
    p.fillRect(0, 257, WIDTH, 2, QColor(style.ACCENT))
    _paint_camera(p, 40, 62, 132)
    p.setPen(QColor(style.TEXT))
    p.setFont(_font(42, QFont.Weight.DemiBold))
    p.drawText(QRect(200, 80, 380, 60), Qt.AlignLeft | Qt.AlignVCenter, APP_NAME)
    p.setPen(QColor(style.MUTED))
    p.setFont(_font(18))
    p.drawText(QRect(202, 142, 380, 28), Qt.AlignLeft | Qt.AlignVCenter, f"Version {__version__}")
    p.setPen(QPen(QColor(style.BORDER), 2))
    p.setBrush(Qt.NoBrush)
    p.drawRect(1, 1, WIDTH - 2, HEIGHT - 2)


def paint_status(p: QPainter, text: str) -> None:
    p.setPen(QColor(TEXT_COLOR))
    p.setFont(_font(TEXT_PX))
    x, y = TEXT_POS
    p.drawText(QRect(x, y - 40, WIDTH - 2 * x, 40), Qt.AlignLeft | Qt.AlignBottom, text)


def render_splash(scale: float = 1.0) -> QImage:
    """The picture without status text (needs a QApplication/QGuiApplication for the fonts)."""
    img = QImage(round(WIDTH * scale), round(HEIGHT * scale), QImage.Format.Format_RGB32)
    img.fill(QColor(style.BG))
    p = QPainter(img)
    p.scale(scale, scale)
    paint_splash(p)
    p.end()
    return img


# ---------------------------------------------------------------------- the two windows
class _QtSplash(QWidget):
    """Used when running from source. (Not QSplashScreen: its show() waits a whole second.)"""

    def __init__(self, qapp: QApplication):
        super().__init__(None, Qt.SplashScreen | Qt.FramelessWindowHint)
        self.setWindowTitle(APP_NAME)
        self.setAttribute(Qt.WA_OpaquePaintEvent)
        self._text = ""
        size = QSize(round(WIDTH * QT_SCALE), round(HEIGHT * QT_SCALE))
        self.setFixedSize(size)
        screen = qapp.primaryScreen()
        dpr = screen.devicePixelRatio() if screen is not None else 1.0
        self._picture = QPixmap.fromImage(render_splash(QT_SCALE * dpr))
        if screen is not None:
            r = QRect(QPoint(0, 0), size)
            r.moveCenter(screen.geometry().center())
            self.move(r.topLeft())

    def paintEvent(self, _e) -> None:
        p = QPainter(self)
        p.drawPixmap(self.rect(), self._picture)
        p.scale(QT_SCALE, QT_SCALE)
        paint_status(p, self._text)
        p.end()

    def status(self, text: str) -> None:
        self._text = f"{text}…"
        self.show()
        self.repaint()
        QApplication.processEvents()        # the event loop isn't running yet: draw it now

    def finish_now(self) -> None:
        self.close()
        self.deleteLater()


class _ExeSplash:
    """The splash PTZController.exe opened by itself. Moving dots show that it's still working."""

    def __init__(self, pyi_splash, tick_s: float = 0.4):
        self._splash = pyi_splash
        self._text = ""
        self._tick_s = tick_s
        self._since = time.monotonic()          # when the current text was set
        self._lock = threading.Lock()
        self._closed = threading.Event()
        threading.Thread(target=self._animate, name="ptz-splash", daemon=True).start()

    def status(self, text: str) -> None:
        with self._lock:
            self._text = text
            self._since = time.monotonic()
            self._send(f"{text}...")

    def _send(self, line: str) -> None:
        if self._closed.is_set():
            return
        try:
            if self._splash.is_alive():
                self._splash.update_text(line)
        except Exception:  # noqa: BLE001 - only a picture, never a reason to fail
            log.debug("splash text failed", exc_info=True)

    def _animate(self) -> None:
        n = 0
        while not self._closed.wait(self._tick_s):
            n += 1
            with self._lock:
                late = time.monotonic() - self._since > STILL_LOADING_S
                text = STILL_LOADING if late else self._text
                if text:
                    self._send(text + "." * (n % 4))

    def finish_now(self) -> None:
        with self._lock:
            self._closed.set()
            self._splash.close()


def _exe_splash():
    """The exe's own splash if there is one on screen, else None."""
    if not getattr(sys, "frozen", False):
        return None
    try:
        import pyi_splash                   # exists only inside the exe
        return _ExeSplash(pyi_splash) if pyi_splash.is_alive() else None
    except Exception:  # noqa: BLE001
        return None


# ---------------------------------------------------------------------- what the app uses
class Splash:
    """Create it as early as possible; status() while loading; close() when the panel is there."""

    def __init__(self) -> None:
        self._win = _exe_splash()
        self.qapp = QApplication.instance() or QApplication(sys.argv[:1])    # keep a reference
        if self._win is None:
            try:
                self._win = _QtSplash(self.qapp)
                self._win.status("Starting")
            except Exception:  # noqa: BLE001
                log.debug("no splash", exc_info=True)

    @property
    def visible(self) -> bool:
        return self._win is not None

    def status(self, text: str) -> None:
        """Say what is happening, in plain words and without dots at the end."""
        if self._win is not None:
            try:
                self._win.status(text)
            except Exception:  # noqa: BLE001
                log.debug("splash text failed", exc_info=True)

    def close(self) -> None:
        """Take the picture away. Safe to call more than once."""
        win, self._win = self._win, None
        if win is not None:
            try:
                win.finish_now()
            except Exception:  # noqa: BLE001
                log.debug("splash close failed", exc_info=True)
