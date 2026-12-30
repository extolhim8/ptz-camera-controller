"""Optional global hotkeys (work while OBS / presentation software is focused).

Ctrl+Alt + Arrows    move (hold)          Ctrl+Alt + PgUp/PgDn  zoom (hold)
Ctrl+Alt + 1..9      recall preset        Ctrl+Alt + Space      STOP
Ctrl+Alt + T         toggle Auto Track    Ctrl+Alt + Z          toggle Auto Zoom

Uses ``pynput`` (optional dependency). Key events arrive on pynput's thread and are
forwarded to the Qt thread through a signal; the movement heartbeat is a Qt timer so a
held hotkey never depends on the OS key-repeat delay.
"""
from __future__ import annotations

import logging
from typing import TYPE_CHECKING, Optional

from PySide6.QtCore import QObject, QTimer, Signal

from ..camera.base import Axis

if TYPE_CHECKING:  # pragma: no cover
    from .app import App

log = logging.getLogger(__name__)


class GlobalHotkeys(QObject):
    keyEvent = Signal(str, bool)   # key name, pressed

    def __init__(self, app: "App"):
        super().__init__()
        self.app = app
        self._listener = None
        self._mods: set = set()
        self._held: set = set()
        self._timer = QTimer(self)
        self._timer.setInterval(100)
        self._timer.timeout.connect(self._heartbeat)
        self.keyEvent.connect(self._on_key)

    def start(self) -> bool:
        try:
            from pynput import keyboard
        except ImportError:
            log.warning("Global hotkeys need 'pynput' (pip install pynput)")
            return False
        k = keyboard.Key
        names = {k.left: "left", k.right: "right", k.up: "up", k.down: "down", k.page_up: "pgup",
                 k.page_down: "pgdn", k.space: "space", k.ctrl_l: "ctrl", k.ctrl_r: "ctrl",
                 k.alt_l: "alt", k.alt_r: "alt", k.alt_gr: "alt"}

        def name(key) -> Optional[str]:
            if key in names:
                return names[key]
            ch = getattr(key, "char", None)
            vk = getattr(key, "vk", None)
            if vk is not None and 0x30 <= vk <= 0x5A:        # digits/letters even with Ctrl held
                return chr(vk).lower()
            return ch.lower() if ch else None

        self._listener = keyboard.Listener(on_press=lambda key: self._emit(name(key), True),
                                           on_release=lambda key: self._emit(name(key), False))
        self._listener.daemon = True
        self._listener.start()
        log.info("Global hotkeys enabled (Ctrl+Alt+…)")
        return True

    def stop(self) -> None:
        if self._listener is not None:
            self._listener.stop()
            self._listener = None
        self._release_all()

    def _emit(self, key: Optional[str], pressed: bool) -> None:
        if key:
            self.keyEvent.emit(key, pressed)

    def _release_all(self) -> None:
        if self._held:
            self._held.clear()
            self.app.ctrl.release(source="hotkey")
        self._timer.stop()

    def _on_key(self, key: str, pressed: bool) -> None:
        if key in ("ctrl", "alt"):
            (self._mods.add if pressed else self._mods.discard)(key)
            if not pressed:
                self._release_all()        # letting go of the modifier ends any hotkey move
            return
        if not pressed:
            if key in self._held:
                self._held.discard(key)
                if key in ("pgup", "pgdn"):
                    self.app.ctrl.release(Axis.ZOOM, "hotkey")
                elif not any(k in self._held for k in ("left", "right", "up", "down")):
                    self.app.ctrl.release(Axis.PAN, "hotkey")
                    self.app.ctrl.release(Axis.TILT, "hotkey")
            return
        if self._mods != {"ctrl", "alt"}:
            return
        if key in ("left", "right", "up", "down", "pgup", "pgdn"):
            if key not in self._held:
                self._held.add(key)
                self._heartbeat()
                self._timer.start()
        elif key == "space":
            self.app.stop_all()
        elif key.isdigit() and key != "0":
            self.app.recall_preset(int(key))
        elif key == "t":
            self.app.set_tracking(not self.app.engine.track_enabled, from_ui=False)
        elif key == "z":
            self.app.set_auto_zoom(not self.app.engine.zoom_enabled, from_ui=False)

    def _heartbeat(self) -> None:
        if not self._held:
            self._timer.stop()
            return
        pan = (1 if "right" in self._held else 0) - (1 if "left" in self._held else 0)
        tilt = (1 if "up" in self._held else 0) - (1 if "down" in self._held else 0)
        if pan or tilt:
            self.app.ctrl.move(pan, tilt, source="hotkey", tap=True)
        zoom = (1 if "pgup" in self._held else 0) - (1 if "pgdn" in self._held else 0)
        if zoom:
            self.app.ctrl.set_velocity(Axis.ZOOM, zoom, "hotkey", tap=True)
