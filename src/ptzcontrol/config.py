"""Application settings: typed dataclasses persisted as JSON.

Loading is forgiving: unknown keys are ignored and missing keys get defaults, so old
config files keep working as settings are added. Bump ``AppConfig.version`` and add a
migration in ``_migrate`` only when a key changes meaning.
"""
from __future__ import annotations

import dataclasses
import json
import logging
import os
import tempfile
import typing
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Optional

log = logging.getLogger(__name__)


@dataclass
class CameraSettings:
    backend: str = "auto"          # auto | uvc | mock
    device: str = ""               # substring of the device name/id; "" = first PTZ-capable camera
    # Control strategy for continuous moves: auto | relative | absolute
    #   relative = camera's own speed-controlled motion (smoothest; needs explicit stop)
    #   absolute = we step the target position every tick (can never run away)
    pan_tilt_mode: str = "auto"
    zoom_mode: str = "auto"
    focus_mode: str = "auto"
    invert_pan: bool = False
    invert_tilt: bool = False


@dataclass
class MotionSettings:
    speed: int = 50                # 1..100  pan/tilt "strength" (UI slider)
    zoom_speed: int = 50           # 1..100
    focus_speed: int = 30          # 1..100
    tick_hz: int = 30              # control loop rate
    hold_timeout_ms: int = 400     # watchdog: a held move must be refreshed within this time
    double_stop: bool = True       # send the stop command twice (USB control transfers can drop)
    hard_stop: bool = False        # after a relative stop, also re-assert absolute position (only if the
                                   # camera reports live positions - verify with tools/probe_camera.py)
    min_move_ms: int = 70          # a very quick tap still moves at least this long (nudge)
    abs_full_sweep_s: float = 5.0  # absolute-stepping speed: seconds to sweep the full range at 100%
    precision_zoom_scaling: bool = True   # slow pan/tilt down when zoomed in
    precision_min_factor: float = 0.3     # speed factor at full zoom
    joystick_gamma: float = 1.6    # response curve for the virtual joystick / gamepad
    manual_override_s: float = 2.0 # manual input pauses auto-tracking motion for this long
    preset_transition_s: float = 0.0  # 0 = camera's own (fast) move; >0 = smooth glide of this length
    # Single-speed cameras (PTZ Pro 2 pans/tilts at ONE speed):
    #  - manual moves are continuous (smooth); the Speed slider becomes the STEP size of a quick tap
    #    (step_min_ms..step_max_ms). Set manual_pulse_below > 0 to emulate slow speeds by pulsing.
    #  - the auto-tracker pulses the motor for small corrections (tracker_pulse_below).
    manual_pulse_below: float = 0.0
    tracker_pulse_below: float = 0.5
    pulse_period_ms: int = 250
    pulse_min_on_ms: int = 60
    # Click vs hold (pad arrows, arrow keys, zoom - / +): a press shorter than tap_hold_ms is a CLICK
    # = one small step; a longer press moves continuously until released. 0 = off (old behaviour:
    # every press moves at once for as long as it is held).
    tap_hold_ms: int = 250
    # One click's step on one-speed cameras = step_min_ms (Step slider 1) .. step_max_ms (slider 100).
    # PTZ Pro 2 (feel_test 2026-12-11): taps under ~60 ms often don't move at all; 90 ms = always
    # the camera's smallest step (pan ~0.6 %, tilt ~3 % of the picture), at wide AND full zoom.
    step_min_ms: int = 90
    step_max_ms: int = 500
    zoom_tap_pct: float = 6.0      # one zoom click = this much more/less magnification (0 = off)
    # Diagonals on cameras whose pan and tilt share one UVC control (PTZ Pro 2 on Windows):
    #  "smooth"   = alternate the two axes' START commands (no STOP in between): the camera runs
    #               both motors at once = a real diagonal (feel_test 2026-12-11). 8 directions.
    #               At 40 ms both motors START in the same video frame; at 80 ms and slower one of
    #               them sometimes starts 60-90 ms earlier (motion_test 2026-12-11 14:49, csv).
    #  "dominant" = move only the axis that is pushed more
    diagonal_mode: str = "smooth"
    diagonal_cycle_ms: int = 40         # smooth: one pan + one tilt command
    # Zoom on cameras with absolute-only zoom (PTZ Pro 2): one native move + predicted stop.
    zoom_glide: bool = True
    zoom_full_s: float = 4.0            # unmeasured default: seconds for the whole range
    zoom_in_knots: Optional[list] = None   # measured [[zoom, seconds_from_wide], ...]
    zoom_out_knots: Optional[list] = None  # measured [[mirrored zoom, seconds_from_tele], ...]
    zoom_latency_s: float = 0.08
    zoom_sticky_below: Optional[int] = None   # None = camera's measured value; 0 = off. Below this
                                              # zoom a moving lens ignores new targets (PTZ Pro 2)
    zoom_hop_s: float = 0.4                   # in that zone zoom in hops this long, each sent while the one
                                              # before still runs: seamless at 0.3-0.6 s (feel_test --zoomchain)
    # Soft limits in raw camera units (None = hardware range)
    pan_min: Optional[int] = None
    pan_max: Optional[int] = None
    tilt_min: Optional[int] = None
    tilt_max: Optional[int] = None
    zoom_min: Optional[int] = None
    zoom_max: Optional[int] = None


@dataclass
class StartupSettings:
    # The camera NEVER moves (or zooms, or changes focus) because the app started: Auto Track /
    # Auto Zoom always start off, no preset is recalled, autofocus is left as the camera has it.
    # (The old auto_track/auto_zoom/auto_focus/recall_preset keys are ignored.)
    start_minimized: bool = False  # start hidden in the tray
    show_preview: bool = False


@dataclass
class UISettings:
    always_on_top: bool = True
    no_focus_steal: bool = False   # clicking the panel won't take keyboard focus from other apps
    opacity: float = 1.0
    idle_opacity: float = 0.92     # opacity while the mouse is away from the panel
    pad_mode: str = "dpad"         # dpad | joystick
    compact: bool = False
    position: Optional[list] = None
    preview_geometry: Optional[list] = None
    preset_slots: int = 6
    size: Optional[list] = None    # [w, h] of the panel after the user resized it
    compact_size: Optional[list] = None   # the same for compact mode (None = as small as possible)
    global_hotkeys: bool = False   # Ctrl+Alt+... hotkeys that work while other apps are focused
    gamepad: bool = True           # Xbox/XInput controller support (auto-detects when plugged in)


@dataclass
class VideoSettings:
    # Where the tracker gets frames from WITHOUT locking the camera away from OBS/Zoom:
    #   none | obs (OBS WebSocket screenshot of a source) | device (a DirectShow device such as
    #   "NDI Webcam Video 1" or "OBS Virtual Camera") | screen (screen region) | direct (open the
    #   PTZ camera itself - exclusive!) | mock (simulator)
    source: str = "obs"            # OBS doesn't lock the camera; only opened while tracking/preview is on
    obs_host: str = "localhost"
    obs_port: int = 4455
    obs_password: str = ""         # empty = read it from OBS's own settings (same PC)
    obs_source: str = ""           # OBS input that shows the PTZ camera; empty = find it automatically
    device_name: str = ""
    screen_rect: Optional[list] = None   # [x, y, w, h]
    width: int = 640               # analysis width (frames are downscaled to this)
    fps: float = 15.0              # analysis rate (25 follows hardly better: tools/track_sim.py)


@dataclass
class TrackingSettings:
    detector: str = "yolox_tiny"   # yolox_tiny | yolox_nano
    confidence: float = 0.40
    min_person_height: float = 0.07   # ignore people smaller than this fraction of the frame
    select_policy: str = "largest_center"  # largest_center | largest | center
    auto_pick: bool = True         # pick someone automatically when tracking starts with no target
    repick_after_lost_s: float = 0.0  # 0 = never auto-switch to another person after losing the target
    reacquire_s: float = 10.0      # look for the same person (by clothing colours) for this long
    appearance_threshold: float = 0.50   # max appearance distance to consider "same person"
    headroom: float = 0.30         # where the face should sit vertically (0 top .. 1 bottom)
    deadzone_x: float = 0.08
    deadzone_y: float = 0.10
    gain: float = 1.5
    max_speed: float = 0.65
    accel: float = 2.5             # max change of speed per second (smoothness; cameras with speed levels)
    lead_s: float = 0.4            # steer by where the target will be this much later: command to picture
                                   # 0.2-0.28 s (feel_test --follow) + OBS snapshot + finding people
    chase_s: float = 1.5           # target ran out of the picture: keep panning that way this long (0 = stop)
    zoom_target_height: float = 0.55  # auto-zoom: person height as a fraction of the frame
    zoom_deadzone: float = 0.10
    zoom_gain: float = 0.9
    zoom_max_speed: float = 0.45
    auto_zoom_min: float = 0.0     # normalised zoom limits for auto-zoom (0 wide .. 1 tele)
    auto_zoom_max: float = 0.8
    lost_zoom_out_s: float = 3.0   # when the target is lost, zoom out after this many seconds (0 = off)
    search_zoom: float = 0.15      # ...down to this normalised zoom
    lost_home_s: float = 0.0       # recall preset 1 after losing the target this long (0 = off)


@dataclass
class AppConfig:
    version: int = 5
    camera: CameraSettings = field(default_factory=CameraSettings)
    motion: MotionSettings = field(default_factory=MotionSettings)
    startup: StartupSettings = field(default_factory=StartupSettings)
    ui: UISettings = field(default_factory=UISettings)
    video: VideoSettings = field(default_factory=VideoSettings)
    tracking: TrackingSettings = field(default_factory=TrackingSettings)
    # presets[camera_key][str(slot)] = {"name":..., "pan":..., "tilt":..., "zoom":..., ...}
    presets: dict = field(default_factory=dict)


# ----------------------------------------------------------------------------- (de)serialisation

def _from_dict(cls, data: Any):
    if not dataclasses.is_dataclass(cls) or not isinstance(data, dict):
        return data
    hints = typing.get_type_hints(cls)
    kwargs = {}
    for f in dataclasses.fields(cls):
        if f.name not in data:
            continue
        val = data[f.name]
        tp = hints.get(f.name)
        if dataclasses.is_dataclass(tp):
            val = _from_dict(tp, val)
        else:
            default = f.default if f.default is not dataclasses.MISSING else None
            val = _coerce(val, default)
        kwargs[f.name] = val
    return cls(**kwargs)


def _coerce(val, default):
    """Coerce JSON values to the type of the default (int/float/bool/str) when obvious."""
    if default is None or val is None:
        return val
    try:
        if isinstance(default, bool):
            return bool(val)
        if isinstance(default, int):
            return int(val)
        if isinstance(default, float):
            return float(val)
        if isinstance(default, str):
            return str(val)
    except (TypeError, ValueError):
        return default
    return val


def to_dict(cfg) -> dict:
    return dataclasses.asdict(cfg)


def _migrate(data: dict) -> dict:
    ver = int(data.get("version", 1) or 1)
    if ver < 2:
        # 2026-11-28 evening: time-shared diagonals looked shaky on the PTZ Pro 2 -> one axis;
        m = data.setdefault("motion", {})
        if m.get("diagonal_mode") == "share":
            m["diagonal_mode"] = "dominant"
        v = data.setdefault("video", {})
        if v.get("source") in (None, "", "none"):
            v["source"] = "obs"
        data["version"] = 2
    if ver < 3:
        # 2026-12-11 (feel_test): diagonals can be smooth after all (both motors run when the
        # START commands alternate with no STOP between) -> "smooth"; taps under ~60 ms often
        # don't move the PTZ Pro 2, so the smallest click step is 90 ms; clicks vs holds.
        m = data.setdefault("motion", {})
        if m.get("diagonal_mode") in (None, "share", "dominant"):
            m["diagonal_mode"] = "smooth"
        if int(m.get("diagonal_cycle_ms", 80) or 80) >= 150:
            m["diagonal_cycle_ms"] = 80
        if int(m.get("step_min_ms", 90) or 90) < 90:
            m["step_min_ms"] = 90
        data["version"] = 3
    if ver < 4:
        # 2026-12-12: 80 ms let one motor start a little before the other ("left first, then
        # diagonal"); at 40 ms both start in the same video frame
        m = data.setdefault("motion", {})
        if int(m.get("diagonal_cycle_ms", 40) or 40) == 80:
            m["diagonal_cycle_ms"] = 40
        m.pop("zoom_hop_s", None)       # hops are seamless now: short ones (0.4 s) are simply better
        data["version"] = 4
    if ver < 5:
        v = data.setdefault("video", {})                # pictures are fetched in parallel now
        if v.get("fps") == 12:
            v["fps"] = 15.0
        data["version"] = 5
    return data


def load_config(path: Path) -> AppConfig:
    if not path.exists():
        return AppConfig()
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return _from_dict(AppConfig, _migrate(data))
    except Exception:  # corrupted config must never stop the app from starting
        log.exception("Could not read %s - using defaults (a backup is kept)", path)
        try:
            path.replace(path.with_suffix(".bad.json"))
        except OSError:
            pass
        return AppConfig()


def save_config(cfg: AppConfig, path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    payload = json.dumps(to_dict(cfg), indent=2)
    fd, tmp = tempfile.mkstemp(prefix=".config.", suffix=".tmp", dir=str(path.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(payload)
        os.replace(tmp, path)
    except Exception:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise
