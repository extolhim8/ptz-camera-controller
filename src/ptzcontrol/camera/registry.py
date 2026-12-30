"""Discover cameras across backends and build the right PTZCamera for the settings.

Adding a backend (VISCA-over-IP, ONVIF, Linux V4L2...): implement ``PTZCamera`` in a new
module, then add it to ``list_cameras`` / ``create_camera`` here. Nothing else changes.
"""
from __future__ import annotations

import logging
import sys
from typing import Optional

from .base import CameraError, CameraInfo, PTZCamera

log = logging.getLogger(__name__)

# Device names that are video *sources* (virtual cams), never PTZ hardware.
VIRTUAL_HINTS = ("obs virtual", "ndi", "camo", "virtual", "snap camera", "xsplit", "unity video")


def uvc_available() -> bool:
    if sys.platform != "win32":
        return False
    try:
        from . import uvc_windows  # noqa: F401
        return True
    except Exception:  # noqa: BLE001
        log.exception("UVC backend unavailable")
        return False


def thread_init() -> None:
    if sys.platform == "win32":
        try:
            from .uvc_windows import thread_init as _ti
            _ti()
        except Exception:  # noqa: BLE001
            pass


def thread_uninit() -> None:
    if sys.platform == "win32":
        try:
            from .uvc_windows import thread_uninit as _tu
            _tu()
        except Exception:  # noqa: BLE001
            pass


def list_cameras(include_mock: bool = True) -> list[CameraInfo]:
    cams: list[CameraInfo] = []
    if uvc_available():
        from .uvc_windows import list_devices
        try:
            cams.extend(list_devices())
        except Exception:  # noqa: BLE001
            log.exception("DirectShow enumeration failed")
    if include_mock:
        from .mock import MockCamera
        cams.append(MockCamera().info)
    return cams


def is_probably_ptz(info: CameraInfo) -> bool:
    if info.backend == "mock":
        return False
    if info.model:
        return True
    low = info.name.lower()
    if any(h in low for h in VIRTUAL_HINTS):
        return False
    return "ptz" in low or "rally" in low or "conference" in low


def pick_camera(cameras: list[CameraInfo], wanted: str) -> Optional[CameraInfo]:
    """Choose by substring of name/id; otherwise the first camera that looks like a PTZ."""
    wanted = (wanted or "").strip().lower()
    if wanted:
        for c in cameras:
            if wanted == c.id.lower() or wanted == c.key:
                return c
        for c in cameras:
            if wanted in c.name.lower() or wanted in c.label().lower():
                return c
    for c in cameras:
        if is_probably_ptz(c):
            return c
    return None


def create_camera(backend: str, device: str, rel_flags: int = -1) -> PTZCamera:
    """Build (not open) a camera for the given settings. Raises CameraError if none found."""
    backend = (backend or "auto").lower()
    if backend == "mock":
        from .mock import MockCamera
        return MockCamera()
    if backend in ("auto", "uvc"):
        if not uvc_available():
            raise CameraError("UVC control needs Windows (DirectShow) - use --mock to try the app")
        from .uvc_windows import UvcCamera, list_devices
        devices = list_devices()
        info = pick_camera(devices, device)
        if info is None:
            seen = ", ".join(d.name for d in devices) or "none"
            log.warning("No PTZ camera among the video devices: %s", seen)
            raise CameraError("No PTZ camera found" + (f" matching '{device}'" if device else "") +
                              f". Is it plugged in (USB) and powered? Video devices Windows shows: {seen}")
        return UvcCamera(info, rel_flags=rel_flags)
    raise CameraError(f"unknown camera backend '{backend}'")
