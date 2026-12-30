"""Frame sources for the tracker - designed NOT to steal the camera from OBS/Zoom.

On Windows a USB camera's video stream can normally be opened by only one app. The PTZ
*controls* are separate (see camera/uvc_windows.py), but the tracker needs pictures, so we
read them from something that is already sharing the feed:

    obs     OBS WebSocket (built into OBS 28+): screenshot of the camera's source in OBS.
            Zero extra setup besides enabling the WebSocket server. Recommended.
    device  Any DirectShow device: "NDI Webcam Video 1" (NDI Tools / DistroAV),
            "OBS Virtual Camera" (set its output type to Source -> your PTZ camera).
    screen  Grab a region of the screen (e.g. OBS's preview) - universal fallback.
    direct  Open the PTZ camera itself. EXCLUSIVE - only when nothing else uses it.
    mock    The built-in simulator (demo / tests).

All sources return BGR numpy frames resized to ``width`` (keeps CPU use low).
"""
from __future__ import annotations

import base64
import logging
import sys
import time
from typing import Optional

import cv2
import numpy as np

from ..config import VideoSettings

log = logging.getLogger(__name__)


class FrameSource:
    name = "none"
    exclusive = False

    def open(self) -> None:
        pass

    def read(self) -> Optional[np.ndarray]:
        raise NotImplementedError

    def close(self) -> None:
        pass

    def describe(self) -> str:
        return self.name


def _resize(frame: np.ndarray, width: int) -> np.ndarray:
    h, w = frame.shape[:2]
    if w <= width:
        return frame
    return cv2.resize(frame, (width, int(h * width / w)), interpolation=cv2.INTER_AREA)


# ----------------------------------------------------------------------------- OBS WebSocket
class OBSWebSocketSource(FrameSource):
    """Small screenshots of one OBS source (the PTZ camera) via the OBS WebSocket. OBS keeps
    the camera; port and password are read from OBS's own settings when OBS runs on this PC."""
    name = "obs"

    def __init__(self, host: str, port: int, password: str, source: str, width: int = 640,
                 camera_hint: str = ""):
        self.host, self.port, self.password, self.source, self.width = host, port, password, source, width
        self.camera_hint = camera_hint
        self.auto_source = not source
        self.warning = ""
        self._dark = 0
        self._cl = None
        self._local = None

    def _connect(self):
        try:
            import obsws_python as obs
        except ImportError as e:
            raise RuntimeError("OBS support needs the 'obsws-python' package (run setup.bat)") from e
        from .obs import connection_params, friendly_error
        host, port, password, self._local = connection_params(self.host, self.port, self.password)
        try:
            return obs.ReqClient(host=host, port=port, password=password or None, timeout=3)
        except Exception as e:  # noqa: BLE001
            raise friendly_error(e, self._local) from None

    def open(self) -> None:
        from .obs import OBSSetupError, find_camera_source
        self._cl = self._connect()
        if self.auto_source:
            name = find_camera_source(self._cl, self.camera_hint)
            if name is None:
                cam = f"“{self.camera_hint}”" if self.camera_hint else "the PTZ camera"
                raise OBSSetupError(f"OBS is connected, but no OBS source shows {cam}. Add the camera to a "
                                    "scene in OBS, or pick the source in Settings › Tracking video › OBS source.")
            self.source = name
            log.info("OBS source for tracking: %s", name)

    def list_sources(self) -> list[str]:
        if self._cl is None:
            self._cl = self._connect()
        resp = self._cl.get_input_list()
        return [i["inputName"] for i in resp.inputs]

    def read(self) -> Optional[np.ndarray]:
        if self._cl is None:
            self.open()
        h = int(self.width * 9 / 16)
        try:
            resp = self._cl.get_source_screenshot(self.source, "jpg", self.width, h, 75)
        except Exception as e:  # noqa: BLE001
            from .obs import OBSSetupError, friendly_error
            if "600" in str(e) or "not found" in str(e).lower():
                raise OBSSetupError(f"OBS has no source called “{self.source}” any more. Pick the camera "
                                    "source in Settings › Tracking video › OBS source.") from None
            raise friendly_error(e, self._local) from None
        data = resp.image_data
        if "," in data:
            data = data.split(",", 1)[1]
        buf = np.frombuffer(base64.b64decode(data), np.uint8)
        frame = cv2.imdecode(buf, cv2.IMREAD_COLOR)
        if frame is not None:
            self._dark = self._dark + 1 if float(frame.mean()) < 3.0 else 0
            self.warning = (f"OBS source “{self.source}” is black. Is the camera showing in OBS? (In the "
                            "source's Properties, untick “Deactivate when not showing”.)") if self._dark >= 10 else ""
        return frame

    def close(self) -> None:
        try:
            if self._cl is not None:
                self._cl.disconnect()
        except Exception:  # noqa: BLE001
            pass
        self._cl = None

    def describe(self) -> str:
        return f"OBS “{self.source}”"


def obs_list_sources(host: str, port: int, password: str) -> list[str]:
    src = OBSWebSocketSource(host, port, password, "x")
    try:
        return src.list_sources()
    finally:
        src.close()


# ----------------------------------------------------------------------------- DirectShow device
class DeviceSource(FrameSource):
    """A capture device by name (OpenCV CAP_DSHOW index == DirectShow enumeration order)."""
    name = "device"

    def __init__(self, device_name: str, width: int = 640, exclusive: bool = False):
        self.device_name = device_name
        self.width = width
        self.exclusive = exclusive
        self._cap = None

    def _index(self) -> int:
        if sys.platform == "win32":
            from ..camera.uvc_windows import list_devices
            names = [d.name for d in list_devices()]
            for i, n in enumerate(names):
                if n == self.device_name:
                    return i
            for i, n in enumerate(names):
                if self.device_name.lower() in n.lower():
                    return i
            raise RuntimeError(f"Video device '{self.device_name}' not found. Available: {', '.join(names)}")
        return int(self.device_name) if self.device_name.isdigit() else 0

    def open(self) -> None:
        idx = self._index()
        api = cv2.CAP_DSHOW if sys.platform == "win32" else cv2.CAP_ANY
        cap = cv2.VideoCapture(idx, api)
        if not cap.isOpened():
            raise RuntimeError(f"Can't open the camera picture “{self.device_name}” — another app (probably OBS "
                               "or Zoom) is using it. Let the tracker read the picture from OBS instead: "
                               "Settings › Tracking video › “Tracker video from” = obs.")
        cap.set(cv2.CAP_PROP_FRAME_WIDTH, 1280)
        cap.set(cv2.CAP_PROP_FRAME_HEIGHT, 720)
        cap.set(cv2.CAP_PROP_BUFFERSIZE, 1)
        self._cap = cap

    def read(self) -> Optional[np.ndarray]:
        if self._cap is None:
            self.open()
        ok, frame = self._cap.read()
        if not ok or frame is None:
            return None
        return _resize(frame, self.width)

    def close(self) -> None:
        if self._cap is not None:
            self._cap.release()
        self._cap = None

    def describe(self) -> str:
        return f"device '{self.device_name}'" + (" (exclusive)" if self.exclusive else "")


# ----------------------------------------------------------------------------- screen region
class ScreenSource(FrameSource):
    name = "screen"

    def __init__(self, rect: Optional[list], width: int = 640):
        self.rect = rect
        self.width = width
        self._sct = None

    def open(self) -> None:
        try:
            import mss
        except ImportError as e:
            raise RuntimeError("Screen capture needs the 'mss' package (run setup.bat)") from e
        if not self.rect or len(self.rect) != 4:
            raise RuntimeError("Pick the screen region in Settings › Tracking video")
        self._sct = mss.mss()

    def read(self) -> Optional[np.ndarray]:
        if self._sct is None:
            self.open()
        x, y, w, h = (int(v) for v in self.rect)
        shot = np.asarray(self._sct.grab({"left": x, "top": y, "width": w, "height": h}))
        return _resize(cv2.cvtColor(shot, cv2.COLOR_BGRA2BGR), self.width)

    def close(self) -> None:
        if self._sct is not None:
            self._sct.close()
        self._sct = None

    def describe(self) -> str:
        return f"screen {self.rect}"


# ----------------------------------------------------------------------------- factory
def create_source(cfg: VideoSettings, camera_name: str = "") -> Optional[FrameSource]:
    kind = (cfg.source or "none").lower()
    if kind == "none":
        return None
    if kind == "obs":
        return OBSWebSocketSource(cfg.obs_host, cfg.obs_port, cfg.obs_password, cfg.obs_source, cfg.width,
                                  camera_hint=camera_name)
    if kind == "device":
        return DeviceSource(cfg.device_name, cfg.width)
    if kind == "direct":
        return DeviceSource(camera_name or cfg.device_name, cfg.width, exclusive=True)
    if kind == "screen":
        return ScreenSource(cfg.screen_rect, cfg.width)
    if kind == "mock":
        from .sim import SimSource
        return SimSource(cfg.width)
    raise ValueError(f"unknown video source '{kind}'")


class RateLimiter:
    def __init__(self, fps: float):
        self.period = 1.0 / max(1.0, fps)
        self._next = 0.0

    def wait(self) -> None:
        now = time.monotonic()
        if now < self._next:
            time.sleep(self._next - now)
            now = self._next
        self._next = now + self.period
