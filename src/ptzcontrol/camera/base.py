"""Backend-neutral camera interface.

Every hardware backend (UVC/DirectShow today; VISCA, ONVIF, V4L2 later) implements
``PTZCamera``. Values are always in the camera's *raw* units; ``Range`` describes them.

Conventions (backends must translate to these):
    pan  +  = right        tilt + = up        zoom + = tele (in)      focus + = far
Relative ("continuous") moves take a signed raw speed; 0 means STOP.

Threading: a PTZCamera instance is NOT thread safe and on Windows holds COM objects that
belong to the thread that opened it. Only ``motion.MotionController`` touches cameras,
from its own worker thread.
"""
from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from enum import Enum
from typing import Optional


class Axis(str, Enum):
    PAN = "pan"
    TILT = "tilt"
    ZOOM = "zoom"
    FOCUS = "focus"

    def __str__(self) -> str:  # pragma: no cover - cosmetic
        return self.value


MOVE_AXES = (Axis.PAN, Axis.TILT, Axis.ZOOM, Axis.FOCUS)


@dataclass(frozen=True)
class Range:
    min: int
    max: int
    step: int = 1
    default: int = 0
    can_auto: bool = False

    @property
    def span(self) -> int:
        return self.max - self.min

    def clamp(self, v: float) -> int:
        return int(max(self.min, min(self.max, round(v))))

    def normalize(self, v: float) -> float:
        return 0.0 if self.span == 0 else (v - self.min) / self.span

    def denormalize(self, t: float) -> int:
        return self.clamp(self.min + t * self.span)

    # --- relative-speed helpers -------------------------------------------------
    def speed_bounds(self) -> tuple[int, int]:
        """(slowest, fastest) magnitude for a relative-speed range."""
        hi = max(abs(self.max), abs(self.min))
        lo = max(1, self.step, self.min if self.min > 0 else 1)
        return min(lo, hi), hi

    def speed_to_raw(self, v: float) -> int:
        """Map a signed speed in [-1, 1] to a signed raw relative value (0 = stop)."""
        if v == 0:
            return 0
        lo, hi = self.speed_bounds()
        mag = lo + (hi - lo) * min(1.0, abs(v))
        mag = max(lo, int(round(mag)))
        return mag if v > 0 else -mag


@dataclass
class Capabilities:
    absolute: dict = field(default_factory=dict)   # Axis -> Range (positions)
    relative: dict = field(default_factory=dict)   # Axis -> Range (speeds)
    combined_pantilt: bool = False                 # one command moves pan+tilt together
    hw_presets: int = 0                            # presets stored IN the camera (slots 1..n)
    readable: set = field(default_factory=set)     # axes whose live position can be read
    image: dict = field(default_factory=dict)      # name -> Range (brightness, ...)

    def can_abs(self, axis: Axis) -> bool:
        return axis in self.absolute

    def can_rel(self, axis: Axis) -> bool:
        return axis in self.relative

    def summary(self) -> str:
        parts = []
        for ax in MOVE_AXES:
            a = self.absolute.get(ax)
            r = self.relative.get(ax)
            s = f"{ax.value}:"
            s += f" abs[{a.min}..{a.max}]" if a else " abs-"
            s += f" rel[{r.min}..{r.max}]" if r else " rel-"
            parts.append(s)
        if self.hw_presets:
            parts.append(f"camera presets: {self.hw_presets}")
        return "; ".join(parts)


@dataclass
class CameraInfo:
    id: str                    # backend-specific unique id (device path, ip:port, ...)
    name: str                  # friendly name, e.g. "PTZ Pro 2"
    backend: str               # "uvc", "mock", ...
    vid: str = ""
    pid: str = ""
    model: str = ""            # resolved model, e.g. "Logitech PTZ Pro 2"

    @property
    def key(self) -> str:
        """Stable key for per-camera settings/presets (survives USB port changes)."""
        if self.vid and self.pid:
            return f"{self.backend}:{self.vid}:{self.pid}:{self.name}".lower()
        return f"{self.backend}:{self.name}".lower()

    def label(self) -> str:
        return self.model or self.name


class CameraError(RuntimeError):
    pass


class PTZCamera(ABC):
    info: CameraInfo
    caps: Capabilities
    # Measured per-model motion facts the controller may use (e.g. zoom motor timing).
    motion_hints: dict = {}

    @abstractmethod
    def open(self) -> None: ...

    @abstractmethod
    def close(self) -> None: ...

    # --- absolute positions --------------------------------------------------------
    @abstractmethod
    def get_abs(self, axis: Axis) -> Optional[int]: ...

    @abstractmethod
    def set_abs(self, axis: Axis, value: int) -> None: ...

    # --- relative (continuous) moves; raw signed speed, 0 = stop ------------------------
    @abstractmethod
    def set_rel(self, axis: Axis, raw_speed: int) -> None: ...

    def set_rel_pantilt(self, pan_raw: int, tilt_raw: int) -> None:
        """Move pan and tilt together. Backends with a combined command override this.
        Separate commands go stop-first: on cameras whose axes share one control the last
        command wins, so a STOP sent after a start would cancel that start."""
        for axis, raw in sorted(((Axis.PAN, pan_raw), (Axis.TILT, tilt_raw)), key=lambda ar: ar[1] != 0):
            self.set_rel(axis, raw)

    # --- presets stored in the camera (caps.hw_presets > 0) --------------------------------
    def hw_preset_save(self, slot: int) -> None:
        raise CameraError("this camera has no built-in presets")

    def hw_preset_recall(self, slot: int) -> None:
        raise CameraError("this camera has no built-in presets")

    def hw_home(self) -> None:
        raise CameraError("this camera has no built-in home position")

    # --- auto modes (focus, ...) ----------------------------------------------------------
    def get_auto(self, axis: Axis) -> Optional[bool]:
        return None

    def set_auto(self, axis: Axis, on: bool) -> None:
        raise CameraError(f"{axis.value} auto mode not supported")

    # --- image properties (brightness, white balance, ...) -------------------------------
    def get_image(self, name: str) -> Optional[tuple[int, bool]]:
        return None

    def set_image(self, name: str, value: int, auto: bool = False) -> None:
        raise CameraError(f"image property {name} not supported")

    def __repr__(self) -> str:  # pragma: no cover
        return f"<{type(self).__name__} {self.info.label()}>"


# Known models by USB id. Extend as cameras are tested (see docs/HARDWARE.md).
KNOWN_MODELS = {
    ("046d", "085f"): "Logitech PTZ Pro 2",
    ("046d", "0853"): "Logitech PTZ Pro",
}


def model_from_usb(vid: str, pid: str) -> str:
    return KNOWN_MODELS.get((vid.lower(), pid.lower()), "")
