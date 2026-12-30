"""MotionController - the single owner of the camera.

Why this exists: the stock controller we replaced sends a "start moving" command and
then nothing, so the camera runs to its end stop. Here every continuous move is a
*lease*:

* Press-and-hold: the UI calls ``set_velocity(axis, v)`` on press and keeps refreshing it
  (heartbeat) while held. ``release()`` / ``stop()`` sends STOP immediately (twice, to
  survive a dropped USB transfer).
* Watchdog: if a lease is not refreshed within ``hold_timeout_ms`` (lost mouse-up, UI
  freeze, crashed tracker) the axis is stopped automatically.
* Absolute stepping mode: instead of "go left", the controller moves a target position a
  little each tick - the camera can never run away because each command is a bounded
  position.
* Sources & priority: manual input (ui/key/hotkey/gamepad) always beats the auto-tracker,
  and pauses tracker motion for ``manual_override_s``.

All camera I/O happens on one worker thread (COM objects are thread-affine on Windows).
Public methods are thread-safe and never block on USB.
"""
from __future__ import annotations

import logging
import math
import queue
import sys
import threading
import time
from concurrent.futures import Future
from dataclasses import dataclass, field, replace
from typing import Callable, Optional

from ..camera.base import MOVE_AXES, Axis, Capabilities, PTZCamera, Range
from ..config import CameraSettings, MotionSettings
from .zoom_model import ZoomCurve, ZoomModel

log = logging.getLogger(__name__)

MANUAL_SOURCES = frozenset({"ui", "key", "hotkey", "gamepad", "joystick", "api"})
TRACKER = "tracker"
NEG_INF = float("-inf")
ZOOM_QUEUE_S = 0.25      # send the next zoom hop this long before the running one ends
ZOOM_KEEP_S = 0.1        # a running hop this close to its end: the camera may already be in the next one
ZOOM_SEND_S = 0.1        # at most ~10 zoom targets per second while the goal keeps changing


@dataclass
class _Lease:
    value: float
    expires: float
    started: float
    # Click-vs-hold ("tap") gate: a pan/tilt press first waits until ``active_from``. Released
    # before that = a click -> one small step; still held = a normal continuous move.
    active_from: float = NEG_INF
    tap: bool = False        # pressed with click-vs-hold semantics (D-pad, arrow keys, zoom buttons)
    press: int = 0           # which button press it belongs to (a diagonal = pan + tilt, one press)
    source: str = ""
    timed: bool = False      # meant to end by itself after its ttl (a step of the tracker)


@dataclass
class CameraState:
    connected: bool = False
    name: str = ""
    model: str = ""
    key: str = ""
    error: str = ""
    positions: dict = field(default_factory=dict)     # Axis -> int | None
    zoom_norm: Optional[float] = None
    zoom_target: Optional[int] = None                 # where the zoom will come to rest (None = unknown)
    moving: frozenset = frozenset()
    autofocus: Optional[bool] = None
    caps: Optional[Capabilities] = None
    modes: dict = field(default_factory=dict)         # Axis -> "relative" | "absolute" | None


@dataclass
class _GotoPlan:
    start: dict
    target: dict
    t0: float
    duration: float
    future: Future
    focus_auto: Optional[bool] = None


def smoothstep(t: float) -> float:
    t = max(0.0, min(1.0, t))
    return t * t * (3 - 2 * t)


def _hires_timer(on: bool) -> bool:
    """Windows waits wake in ~15.6 ms steps unless the process asks for 1 ms timers. Click steps
    are 60-500 ms long, so they need ms timing to be the same size every time."""
    if sys.platform != "win32":
        return False
    try:
        import ctypes
        winmm = ctypes.WinDLL("winmm")
        return (winmm.timeBeginPeriod if on else winmm.timeEndPeriod)(1) == 0
    except Exception:  # noqa: BLE001
        return False


class MotionController:
    def __init__(self, cam_cfg: CameraSettings, motion_cfg: MotionSettings,
                 camera_factory: Callable[[], PTZCamera], *,
                 clock: Callable[[], float] = time.monotonic, threaded: bool = True,
                 thread_init: Callable[[], None] = lambda: None,
                 thread_uninit: Callable[[], None] = lambda: None):
        self.cam_cfg = cam_cfg
        self.cfg = motion_cfg
        self._factory = camera_factory
        self._clock = clock
        self._threaded = threaded
        self._thread_init = thread_init
        self._thread_uninit = thread_uninit

        self._lock = threading.RLock()
        self._leases: dict[Axis, dict[str, _Lease]] = {ax: {} for ax in MOVE_AXES}
        # finished clicks: small steps that end by themselves - one running + at most one waiting
        self._steps: dict[Axis, list[_Lease]] = {ax: [] for ax in MOVE_AXES}
        # STOP while a button/key/stick is still held: ignored until it is released (source -> last seen)
        self._latched: dict[str, float] = {}
        self._calls: "queue.Queue[tuple[Callable, Future]]" = queue.Queue()
        self._wake = threading.Event()
        self._quit = False
        self._thread: Optional[threading.Thread] = None
        self._force_stop = False
        self._goto: Optional[_GotoPlan] = None
        self._last_manual = NEG_INF
        self._eff_lease: dict = {ax: None for ax in MOVE_AXES}   # lease chosen this tick (zoom clicks)
        self._presses = 0
        self._diag_switch_at: Optional[float] = None

        self._cam: Optional[PTZCamera] = None
        self._next_connect = 0.0
        self._last_tick = clock()
        self._reset_axis_state()

        self.state = CameraState()
        self._listeners: list[Callable[[CameraState], None]] = []
        self._next_poll = 0.0

    # ======================================================================== lifecycle
    def start(self) -> None:
        if not self._threaded:
            return
        self._thread = threading.Thread(target=self._run, name="ptz-motion", daemon=True)
        self._thread.start()

    def shutdown(self, timeout: float = 2.0) -> None:
        self.stop_all()
        self._quit = True
        self._wake.set()
        if self._thread is not None:
            self._thread.join(timeout)
        elif self._cam is not None:
            self._close_camera()

    def add_listener(self, fn: Callable[[CameraState], None]) -> None:
        self._listeners.append(fn)

    def update_settings(self, cam_cfg: CameraSettings, motion_cfg: MotionSettings,
                        reconnect: bool = False) -> None:
        with self._lock:
            self.cam_cfg = cam_cfg
            self.cfg = motion_cfg
        if reconnect:
            self.call(lambda cam: self._close_camera())
        self._wake.set()

    def set_camera_factory(self, factory: Callable[[], PTZCamera]) -> None:
        self._factory = factory
        self.call(lambda cam: self._close_camera())

    # ======================================================================== public motion API
    def set_velocity(self, axis: Axis, v: float, source: str = "ui", ttl: Optional[float] = None,
                     tap: bool = False, timed: bool = False) -> None:
        """Start/continue moving ``axis`` at signed speed v in [-1, 1] (0 = this source stops).

        Must be refreshed within ``ttl`` seconds (default hold_timeout_ms) or the watchdog stops it.
        ``tap=True`` (buttons and keys): a click (released before ``tap_hold_ms``) makes ONE small
        step; only a press that is still held after ``tap_hold_ms`` moves continuously.
        """
        v = max(-1.0, min(1.0, float(v)))
        now = self._clock()
        if ttl is None:
            ttl = self.cfg.hold_timeout_ms / 1000.0
        with self._lock:
            if source in self._latched:
                if now - self._latched[source] <= self.cfg.hold_timeout_ms / 1000.0:
                    self._latched[source] = now      # still held since STOP: no new move
                    return
                del self._latched[source]
            leases = self._leases[axis]
            if v == 0.0:
                leases.pop(source, None)
            else:
                old = leases.get(source)
                if old is not None:
                    old.value, old.expires = v, max(old.expires, now + ttl)
                else:
                    active_from = NEG_INF
                    tap = tap and source in MANUAL_SOURCES
                    self._presses += 1
                    press = self._presses
                    if tap and axis in (Axis.PAN, Axis.TILT) and self.cfg.tap_hold_ms > 0:
                        other = self._leases[Axis.TILT if axis == Axis.PAN else Axis.PAN].get(source)
                        # same press, new direction (D-pad slide, second arrow key): keep its state
                        if other is not None:
                            active_from, press = other.active_from, other.press
                        else:
                            active_from = now + self.cfg.tap_hold_ms / 1000.0
                    leases[source] = _Lease(v, now + ttl, now, active_from, tap, press, source, timed)
                if source in MANUAL_SOURCES:
                    self._last_manual = now
                    self._cancel_goto("manual input")
        self._wake.set()

    def move(self, pan: float = 0.0, tilt: float = 0.0, source: str = "ui", ttl: Optional[float] = None,
             tap: bool = False) -> None:
        # non-zero axes first: a direction change keeps the press's click/hold state (see set_velocity)
        for ax, v in sorted(((Axis.PAN, pan), (Axis.TILT, tilt)), key=lambda av: av[1] == 0):
            self.set_velocity(ax, v, source, ttl, tap)

    def tap(self, axis: Axis, direction: float, source: str = "ui") -> None:
        """One click: press + release (e.g. a mouse-wheel notch) -> one small step."""
        if axis == Axis.ZOOM and self._zoom_model is not None and self.cfg.zoom_tap_pct > 0:
            now = self._clock()                  # every notch of a fast wheel spin counts
            with self._lock:
                if source in self._latched and now - self._latched[source] <= self.cfg.hold_timeout_ms / 1000.0:
                    return
                self._zoom_clicks += 1 if direction > 0 else -1
                self._last_manual = now
                self._cancel_goto("manual input")
            self._wake.set()
            return
        self.set_velocity(axis, direction, source, tap=True)
        self.release(axis, source)

    def release(self, axis: Optional[Axis] = None, source: str = "ui") -> None:
        """Button released: stop now, but honour ``min_move_ms`` so a quick tap still nudges.
        A click-vs-hold press released before it started moving becomes one small step."""
        now = self._clock()
        with self._lock:
            self._latched.pop(source, None)
            for ax in ([axis] if axis else list(MOVE_AXES)):
                lease = self._leases[ax].get(source)
                if lease is None:
                    continue
                if lease.active_from > now:
                    del self._leases[ax][source]
                    self._click_to_step(ax, lease, now)
                    continue
                end = max(lease.started, lease.active_from) + self._min_move_s(ax)
                if end > now:
                    lease.expires = end         # finish the nudge, then the watchdog ends it
                else:
                    del self._leases[ax][source]
        self._wake.set()

    def _click_to_step(self, axis: Axis, lease: _Lease, now: float) -> None:
        """A click: move for one tap step (the Step slider). Steps of different clicks run one after
        another, with at most ONE waiting: clicking faster than the camera steps must not make it
        move on for seconds afterwards. A diagonal click steps both ways together (smooth diagonals);
        where the camera moves one axis at a time ("dominant" on a shared control) pan, then tilt."""
        axes = [axis]
        if axis in (Axis.PAN, Axis.TILT) and self._shared_now():
            axes.append(Axis.TILT if axis == Axis.PAN else Axis.PAN)
        together = self.cfg.diagonal_mode != "dominant"
        earlier = [s for ax in axes for s in self._steps[ax] if s.expires > now
                   and not (together and s.press == lease.press)]
        waiting = [s for s in earlier if s.active_from > now and s.press != lease.press]
        if waiting:
            if not any(s in self._steps[axis] and s.value * lease.value < 0 for s in waiting):
                return                       # one step is waiting already: this click adds nothing
            for ax in axes:                  # clicked the other way: that replaces the waiting step
                self._steps[ax] = [s for s in self._steps[ax] if s not in waiting]
            earlier = [s for s in earlier if s not in waiting]
        start = max([now] + [s.expires + 0.03 for s in earlier])
        lease.active_from = lease.started = start
        lease.expires = start + self._min_move_s(axis)
        self._steps[axis].append(lease)
        pair = [s for ax in axes for s in self._steps[ax] if s.press == lease.press]
        if together and len(pair) == 2:      # diagonal: the second motor gets its START half a cycle
            end = max(s.expires for s in pair) + self.cfg.diagonal_cycle_ms / 2000.0
            for s in pair:                   # later - both must still run for a whole step
                s.expires = end

    def _clear_moves(self) -> None:
        """Forget every requested move (call with the lock held)."""
        for ax in MOVE_AXES:
            self._leases[ax].clear()
            self._steps[ax].clear()

    def _shared_now(self) -> bool:
        caps = self.state.caps
        return bool(caps) and not caps.combined_pantilt and Axis.PAN in caps.relative \
            and Axis.TILT in caps.relative

    def single_speed(self, axis: Axis) -> bool:
        caps = self.state.caps
        rng = caps.relative.get(axis) if caps else None
        return rng is not None and rng.speed_bounds()[1] <= 1 and axis not in caps.absolute

    def step_ms(self) -> int:
        """Tap step size for single-speed pan/tilt, from the Speed/Step slider."""
        k = max(0.0, min(1.0, (self.cfg.speed - 1) / 99.0))
        # squared: the lower half of the slider is for fine steps (50 = a quarter of the way)
        return int(self.cfg.step_min_ms + k * k * (self.cfg.step_max_ms - self.cfg.step_min_ms))

    def _min_move_s(self, axis: Axis) -> float:
        if axis in (Axis.PAN, Axis.TILT) and self.single_speed(axis):
            return self.step_ms() / 1000.0
        return self.cfg.min_move_ms / 1000.0

    def stop(self, axis: Optional[Axis] = None, source: Optional[str] = None) -> None:
        """Immediate stop of one axis/source (or everything)."""
        with self._lock:
            for ax in ([axis] if axis else list(MOVE_AXES)):
                if source is None:
                    self._leases[ax].clear()
                    self._steps[ax].clear()
                else:
                    self._leases[ax].pop(source, None)
                    self._steps[ax] = [s for s in self._steps[ax] if s.source != source]
        self._wake.set()

    def stop_all(self) -> None:
        """PANIC STOP: clear everything and re-send STOP on every axis, whatever we think the state is."""
        now = self._clock()
        with self._lock:
            for ax in MOVE_AXES:             # whatever is still held stays stopped until released
                self._latched.update({src: now for src in self._leases[ax] if src in MANUAL_SOURCES})
            self._clear_moves()
            self._cancel_goto("stop")
            self._force_stop = True
        self._wake.set()

    def manual_active(self, within: Optional[float] = None) -> bool:
        within = self.cfg.manual_override_s if within is None else within
        return (self._clock() - self._last_manual) < within

    def note_manual(self) -> None:
        """Mark manual activity (e.g. preset recall) so the tracker yields."""
        self._last_manual = self._clock()

    # ---- jobs that run on the camera thread ------------------------------------------
    def call(self, fn: Callable[[PTZCamera], object]) -> Future:
        fut: Future = Future()
        self._calls.put((fn, fut))
        self._wake.set()
        return fut

    def set_absolute(self, axis: Axis, value: int) -> Future:
        def job(cam: PTZCamera):
            if axis == Axis.ZOOM and self._zoom_model is not None:
                rng = cam.caps.absolute[Axis.ZOOM]
                lo, hi = self._limits(Axis.ZOOM, rng)
                self._zoom_goal = rng.clamp(max(lo, min(hi, value)))    # _drive_zoom takes it there
                return
            self._send_stop(axis, force=True)
            self._set_abs(cam, axis, value)
            self._abs_pos[axis] = float(value)
            self._abs_sent[axis] = int(value)
        self.note_manual()
        return self.call(job)

    def set_autofocus(self, on: bool) -> Future:
        def job(cam: PTZCamera):
            cam.set_auto(Axis.FOCUS, on)
            self.state = replace(self.state, autofocus=on)
            self._emit()
        return self.call(job)

    def capture_position(self) -> Future:
        """Future -> dict with raw positions (and focus auto flag) for presets."""
        def job(cam: PTZCamera):
            out: dict = {}
            for ax in MOVE_AXES:
                if ax in cam.caps.absolute:
                    try:
                        v = cam.get_abs(ax)
                    except Exception:  # noqa: BLE001
                        v = None
                    if ax == Axis.ZOOM and self._zoom_model is not None:
                        v = int(round(self._zoom_model.update(self._clock())))
                    if v is None and self._abs_pos.get(ax) is not None:
                        v = int(round(self._abs_pos[ax]))
                    if v is not None:
                        out[ax.value] = int(v)
            af = cam.get_auto(Axis.FOCUS)
            if af is not None:
                out["autofocus"] = bool(af)
            return out
        return self.call(job)

    def hw_preset(self, op: str, slot: int = 0, focus: Optional[dict] = None) -> Future:
        """Presets stored IN the camera (caps.hw_presets > 0): op = "save" | "recall" | "home".
        The camera moves pan/tilt (and zoom) itself - the only exact pan/tilt return on cameras
        that can't report their position. ``focus`` = {"autofocus": bool, "focus": int} is
        re-applied once the move has finished."""
        def job(cam: PTZCamera):
            if op == "save":
                cam.hw_preset_save(slot)
                return True
            with self._lock:
                self._clear_moves()
                self._cancel_goto("camera preset")
            # stop pan/tilt BEFORE the recall, and no delayed second STOP after it (it would
            # abort the camera's own move)
            for ax in (Axis.PAN, Axis.TILT):
                if ax in cam.caps.relative and self._rel_sent.get(ax):
                    self._send_stop(ax, force=True, schedule_repeat=False)
                self._restop_at.pop(ax, None)
            self._forget_zoom_goal()
            if op == "home":
                cam.hw_home()
            else:
                cam.hw_preset_recall(slot)
            now = self._clock()
            self._zoom_resync = [now + 0.4, now + 10.0]   # the camera moved the zoom on its own
            self._pending_focus = (now + 10.0, focus) if focus else None
            log.info("camera preset %s %s", op, slot or "")
            return True
        self.note_manual()
        return self.call(job)

    def _apply_pending_focus(self, cam: PTZCamera) -> None:
        pf, self._pending_focus = self._pending_focus[1], None
        try:
            if pf.get("autofocus") is not None:
                cam.set_auto(Axis.FOCUS, bool(pf["autofocus"]))
            if pf.get("autofocus") is False and pf.get("focus") is not None and Axis.FOCUS in cam.caps.absolute:
                self._set_abs(cam, Axis.FOCUS, int(pf["focus"]))
        except Exception as e:  # noqa: BLE001
            log.debug("preset focus not applied: %s", e)

    def _resync_zoom(self, cam: PTZCamera, now: float, final: bool) -> None:
        m = self._zoom_model
        if m is None:
            return
        try:
            v = cam.get_abs(Axis.ZOOM)
        except Exception:  # noqa: BLE001
            v = None
        if v is None:
            return
        if final:
            m.resync(v, now)
        elif abs(v - m.heading()) >= 1:
            m.command(v, now, force=True)        # the camera's own move: never deferred
        self._abs_sent[Axis.ZOOM] = int(v)
        self._abs_pos[Axis.ZOOM] = None
        log.debug("zoom resync -> %s (final=%s)", v, final)

    def goto(self, positions: dict, duration: float = 0.0) -> Future:
        """Move to absolute positions {"pan": int, "tilt": int, "zoom": int, "focus": int, "autofocus": bool}."""
        fut: Future = Future()
        target = {Axis(k): int(v) for k, v in positions.items() if k in {a.value for a in MOVE_AXES}}
        focus_auto = positions.get("autofocus")

        def job(cam: PTZCamera):
            with self._lock:
                self._clear_moves()
                self._cancel_goto("new goto")
            self._forget_zoom_goal()
            for ax in MOVE_AXES:
                self._send_stop(ax, force=ax in cam.caps.relative)
            tgt = {ax: v for ax, v in target.items() if ax in cam.caps.absolute}
            if focus_auto:
                tgt.pop(Axis.FOCUS, None)
            start = {}
            for ax in tgt:
                cur = None
                try:
                    cur = cam.get_abs(ax)
                except Exception:  # noqa: BLE001
                    pass
                start[ax] = float(cur if cur is not None else tgt[ax])
            plan = _GotoPlan(start, tgt, self._clock(), max(0.0, duration), fut, focus_auto)
            if focus_auto is not None:
                try:
                    cam.set_auto(Axis.FOCUS, bool(focus_auto))
                except Exception:  # noqa: BLE001
                    log.debug("focus auto not supported")
            if plan.duration <= 0:
                for ax, v in tgt.items():
                    if ax == Axis.ZOOM and self._zoom_model is not None:
                        self._zoom_goal = v
                        continue
                    self._set_abs(cam, ax, v)
                    self._abs_pos[ax] = float(v)
                    self._abs_sent[ax] = v
                fut.set_result(True)
            else:
                with self._lock:
                    self._goto = plan
            return True

        self.note_manual()
        inner = self.call(job)

        def _propagate(f: Future):
            if f.exception() is not None and not fut.done():
                fut.set_exception(f.exception())
        inner.add_done_callback(_propagate)
        return fut

    # ======================================================================== worker
    def _run(self) -> None:
        self._thread_init()
        hires = _hires_timer(True)          # 1 ms waits on Windows (default is ~15.6 ms)
        try:
            timeout = 1.0 / max(5, self.cfg.tick_hz)
            while not self._quit:
                self._wake.wait(timeout)
                self._wake.clear()
                if self._quit:
                    break
                self.tick()
                timeout = 1.0 / max(5, self.cfg.tick_hz)
                now = self._clock()
                dl = self._next_deadline(now)
                if dl is not None:
                    timeout = max(0.0005, min(timeout, dl - now + 0.0005))
        finally:
            try:
                self._close_camera()
            finally:
                if hires:
                    _hires_timer(False)
                self._thread_uninit()

    def tick(self) -> None:
        """One control step. Called by the worker thread (or directly by tests)."""
        now = self._clock()
        if self._cam is None:
            if now >= self._next_connect:
                self._connect()
            if self._cam is None:
                self._fail_pending_calls("camera not connected")
                return
        try:
            self._drain_calls()
            self._control(now)
            self._poll(now)
        except Exception as e:  # noqa: BLE001 - any USB/COM error -> reconnect
            log.warning("Camera error, reconnecting: %s", e)
            self._close_camera(error=str(e))
            self._next_connect = now + 0.5

    # ---- connection --------------------------------------------------------------------
    def _connect(self) -> None:
        try:
            cam = self._factory()
            cam.open()
        except Exception as e:  # noqa: BLE001
            msg = str(e) or type(e).__name__
            if msg != self.state.error:
                log.warning("Camera not available: %s", msg)
            self.state = CameraState(connected=False, error=msg)
            self._emit()
            self._next_connect = self._clock() + 2.0
            return
        self._cam = cam
        self._reset_axis_state()
        modes = {ax: self._resolve_mode(ax, cam.caps) for ax in MOVE_AXES}
        self._zoom_model = None
        zr = cam.caps.absolute.get(Axis.ZOOM)
        if zr is not None and Axis.ZOOM not in cam.caps.relative:
            start = None
            try:
                start = cam.get_abs(Axis.ZOOM)
            except Exception:  # noqa: BLE001
                pass
            self._zoom_model = self._make_zoom_model(zr, start, getattr(cam, "motion_hints", {}) or {})
        af = None
        try:
            af = cam.get_auto(Axis.FOCUS)
        except Exception:  # noqa: BLE001
            pass
        self.state = CameraState(connected=True, name=cam.info.name, model=cam.info.label(),
                                 key=cam.info.key, caps=cam.caps, modes=modes, autofocus=af)
        log.info("Camera connected: %s  modes=%s", cam.info.label(),
                 {a.value: m for a, m in modes.items()})
        # make sure nothing is moving from a previous session / the IR remote
        for ax in MOVE_AXES:
            if ax in cam.caps.relative:
                try:
                    self._send_stop(ax, force=True)
                except Exception:  # noqa: BLE001
                    pass
        self._next_poll = 0.0
        self._emit()

    def _make_zoom_model(self, zr: Range, start, hints: dict) -> ZoomModel:
        """Settings override the camera's measured hints, which override a linear guess."""
        c = self.cfg

        def curve(knots_cfg, key):
            knots = knots_cfg or hints.get(key)
            return ZoomCurve.from_knots(knots) if knots else ZoomCurve.linear(zr.min, zr.max, c.zoom_full_s)
        self._zoom_lead = c.zoom_latency_s
        self._zoom_lead_in = c.zoom_latency_s if c.zoom_in_knots else hints.get("zoom_lead_in_s", c.zoom_latency_s)
        self._zoom_lead_out = c.zoom_latency_s if c.zoom_out_knots else hints.get("zoom_lead_out_s", c.zoom_latency_s)
        self._zoom_sticky = hints.get("zoom_sticky_below") if c.zoom_sticky_below is None \
            else (c.zoom_sticky_below or None)
        return ZoomModel(zr.min, zr.max, curve(c.zoom_in_knots, "zoom_in_knots"),
                         curve(c.zoom_out_knots, "zoom_out_knots"), self._zoom_lead, pos=start,
                         start_in_s=0.0 if c.zoom_in_knots else hints.get("zoom_start_in_s", 0.0),
                         start_out_s=0.0 if c.zoom_out_knots else hints.get("zoom_start_out_s", 0.0),
                         sticky_below=self._zoom_sticky, chain_in_s=hints.get("zoom_chain_in_s", 0.0),
                         chain_out_s=hints.get("zoom_chain_out_s", 0.0))

    def _stop_lead(self) -> float:
        """How long the lens keeps going after a stop command (direction-dependent)."""
        m = self._zoom_model
        if m is None or m.settled():
            return 0.0
        return getattr(self, "_zoom_lead_in", self._zoom_lead) if m.target > m.pos \
            else getattr(self, "_zoom_lead_out", self._zoom_lead)

    def _close_camera(self, error: str = "") -> None:
        cam, self._cam = self._cam, None
        if cam is not None:
            try:
                cam.close()
            except Exception:  # noqa: BLE001
                pass
        self._reset_axis_state()
        with self._lock:
            if self._goto is not None:
                self._cancel_goto("camera closed")
        self.state = CameraState(connected=False, error=error)
        self._emit()

    def _reset_axis_state(self) -> None:
        self._rel_sent: dict[Axis, Optional[int]] = {ax: None for ax in MOVE_AXES}
        self._rel_time: dict[Axis, float] = {ax: NEG_INF for ax in MOVE_AXES}
        self._restop_at: dict[Axis, float] = {}
        self._restop_pair: set = set()
        self._abs_pos: dict[Axis, Optional[float]] = {ax: None for ax in MOVE_AXES}
        self._abs_sent: dict[Axis, Optional[int]] = {ax: None for ax in MOVE_AXES}
        self._moving: set = set()
        self._pulse_t0: dict[Axis, Optional[float]] = {ax: None for ax in MOVE_AXES}
        self._forget_zoom_goal()
        self._diag_t0: Optional[float] = None
        self._diag_axis: Optional[Axis] = None
        self._diag_switch_at = None
        self._blend = False
        self._last_slice: Optional[tuple] = None
        self._zoom_resync: list = []
        self._pending_focus: Optional[tuple] = None        # (when, {"autofocus":, "focus":})
        if not hasattr(self, "_zoom_model"):
            self._zoom_model: Optional[ZoomModel] = None
            self._zoom_lead = self.cfg.zoom_latency_s
            self._zoom_sticky: Optional[float] = None

    def _drain_calls(self) -> None:
        while True:
            try:
                fn, fut = self._calls.get_nowait()
            except queue.Empty:
                return
            if fut.set_running_or_notify_cancel():
                try:
                    fut.set_result(fn(self._cam))
                except Exception as e:  # noqa: BLE001
                    log.debug("camera job failed: %s", e)
                    fut.set_exception(e)

    def _fail_pending_calls(self, msg: str) -> None:
        while True:
            try:
                _fn, fut = self._calls.get_nowait()
            except queue.Empty:
                return
            if fut.set_running_or_notify_cancel():
                fut.set_exception(RuntimeError(msg))

    # ---- mode selection -------------------------------------------------------------------
    def _resolve_mode(self, axis: Axis, caps: Capabilities) -> Optional[str]:
        pref = {Axis.PAN: self.cam_cfg.pan_tilt_mode, Axis.TILT: self.cam_cfg.pan_tilt_mode,
                Axis.ZOOM: self.cam_cfg.zoom_mode, Axis.FOCUS: self.cam_cfg.focus_mode}[axis]
        can_rel, can_abs = caps.can_rel(axis), caps.can_abs(axis)
        if pref == "relative" and can_rel:
            return "relative"
        if pref == "absolute" and can_abs:
            return "absolute"
        if axis in (Axis.PAN, Axis.TILT):
            if can_rel and caps.relative[axis].speed_bounds()[1] >= 2:
                return "relative"          # camera-native smooth speed control
            if can_abs:
                return "absolute"
            return "relative" if can_rel else None
        if can_abs and caps.absolute[axis].span >= 30:
            return "absolute"              # zoom/focus: fine-grained stepping is smooth & bounded
        if can_rel:
            return "relative"
        return "absolute" if can_abs else None

    # ---- the control law ---------------------------------------------------------------------
    def _limits(self, axis: Axis, rng: Optional[Range]) -> tuple[float, float]:
        lo = getattr(self.cfg, f"{axis.value}_min", None)
        hi = getattr(self.cfg, f"{axis.value}_max", None)
        if rng is not None:
            lo = rng.min if lo is None else max(rng.min, lo)
            hi = rng.max if hi is None else min(rng.max, hi)
        return (NEG_INF if lo is None else lo, math.inf if hi is None else hi)

    def _effective(self, axis: Axis, now: float) -> tuple[float, str]:
        with self._lock:
            leases = self._leases[axis]
            self._eff_lease[axis] = None
            for src in [s for s, l in leases.items() if l.expires <= now]:
                lease = leases.pop(src)
                if not lease.timed and lease.active_from <= now and \
                        now - lease.started > self._min_move_s(axis) + 0.05:   # not a finished tap-step
                    log.info("Watchdog: %s lease on %s expired -> stop", src, axis.value)
            active = {s: l for s, l in leases.items() if l.active_from <= now}   # clicks wait (tap gate)
            manual = [(s, l) for s, l in active.items() if s != TRACKER]
            self._steps[axis] = [s for s in self._steps[axis] if s.expires > now]
            if manual:
                # a real hold takes over from click steps that are still to come, on both axes
                if axis in (Axis.PAN, Axis.TILT):
                    self._steps[Axis.PAN].clear()
                    self._steps[Axis.TILT].clear()
                src, lease = max(manual, key=lambda sl: sl[1].started)
                self._eff_lease[axis] = lease
                return self._scale_manual(axis, lease.value), src
            step = next((s for s in self._steps[axis] if s.active_from <= now), None)
            if step is not None:
                return self._scale_manual(axis, step.value), step.source
            if not active:
                return 0.0, ""
            if self.manual_active():
                return 0.0, ""
            return (active[TRACKER].value, TRACKER) if TRACKER in active else (0.0, "")

    def _next_deadline(self, now: float) -> Optional[float]:
        """Earliest future moment the worker must act (a click step ending, a held press turning
        into a move, a repeat-STOP, a diagonal slice switch) - so short steps are timed to the ms."""
        with self._lock:
            moves = [l for ax in MOVE_AXES for l in (*self._leases[ax].values(), *self._steps[ax])]
            times = [l.expires for l in moves] + [l.active_from for l in moves]
        times += list(self._restop_at.values())
        if self._diag_switch_at is not None:
            times.append(self._diag_switch_at)
        future = [t for t in times if t > now]
        return min(future) if future else None

    def _scale_manual(self, axis: Axis, v: float) -> float:
        if axis in (Axis.PAN, Axis.TILT):
            if self.single_speed(axis) and self.cfg.manual_pulse_below <= 0:
                return v                       # one native speed: slider is the tap STEP size instead
            k = self.cfg.speed / 100.0
            if self.cfg.precision_zoom_scaling and self.state.zoom_norm is not None:
                k *= 1.0 - (1.0 - self.cfg.precision_min_factor) * self.state.zoom_norm
        elif axis == Axis.ZOOM:
            k = self.cfg.zoom_speed / 100.0
        else:
            k = self.cfg.focus_speed / 100.0
        return v * max(0.01, min(1.0, k))

    def _control(self, now: float) -> None:
        cam = self._cam
        assert cam is not None
        dt = max(0.0, min(0.1, now - self._last_tick))
        self._last_tick = now
        caps = cam.caps
        modes = self.state.modes

        if self._force_stop:
            self._force_stop = False
            for ax in MOVE_AXES:
                if modes.get(ax) == "relative" or (ax in caps.relative and modes.get(ax) is None):
                    self._send_stop(ax, force=True)
                elif ax == Axis.ZOOM and self._zoom_model is not None:
                    # only stop a moving lens; a resting one gets no command - the model may not know
                    # a zoom the IR remote made
                    if len(self._zoom_resync) == 2:      # a camera preset was recalled a moment ago
                        self._zoom_resync.pop(0)
                        self._resync_zoom(cam, now, final=False)
                    self._stop_zoom(cam, now)
                elif modes.get(ax) == "absolute" and ax in caps.readable and ax in self.state.moving:
                    # pin a motor we are stepping (a resting one gets no command: re-sending focus
                    # would switch the camera's autofocus off)
                    pos = cam.get_abs(ax)           # pin wherever the motor is right now
                    if pos is not None:
                        self._set_abs(cam, ax, pos)
                        self._abs_pos[ax] = float(pos)
                        self._abs_sent[ax] = pos
            self._moving.clear()

        with self._lock:
            plan = self._goto
        if plan is not None:
            self._run_goto(cam, plan, now)
        if self._zoom_resync and now >= self._zoom_resync[0]:
            self._zoom_resync.pop(0)
            self._resync_zoom(cam, now, final=not self._zoom_resync)
        if self._pending_focus is not None and now >= self._pending_focus[0]:
            self._apply_pending_focus(cam)

        eff = {ax: self._effective(ax, now) for ax in MOVE_AXES}
        v = {ax: eff[ax][0] for ax in MOVE_AXES}
        src = {ax: eff[ax][1] for ax in MOVE_AXES}
        self._src = src
        if self.cam_cfg.invert_pan:
            v[Axis.PAN] = -v[Axis.PAN]
        if self.cam_cfg.invert_tilt:
            v[Axis.TILT] = -v[Axis.TILT]

        # soft limits for relative moves (needs live position read-back)
        for ax in (Axis.PAN, Axis.TILT, Axis.ZOOM):
            if v[ax] and modes.get(ax) == "relative" and ax in caps.readable:
                lo, hi = self._limits(ax, caps.absolute.get(ax))
                if lo > NEG_INF or hi < math.inf:
                    pos = cam.get_abs(ax)
                    if pos is not None and ((v[ax] > 0 and pos >= hi) or (v[ax] < 0 and pos <= lo)):
                        v[ax] = 0.0

        rel_pt = modes.get(Axis.PAN) == "relative" and modes.get(Axis.TILT) == "relative"
        if rel_pt:
            self._apply_rel_pantilt(cam, v[Axis.PAN], v[Axis.TILT], now)
        for ax in MOVE_AXES:
            mode = modes.get(ax)
            if rel_pt and ax in (Axis.PAN, Axis.TILT):
                continue
            if mode == "relative":
                self._apply_rel(cam, ax, v[ax], now)
            elif ax == Axis.ZOOM and self._zoom_model is not None:
                self._apply_zoom(cam, v[ax], src[ax], now, dt)
            elif mode == "absolute":
                self._apply_abs(cam, ax, v[ax], dt)

        # second STOP for reliability
        for ax, t in list(self._restop_at.items()):
            if now >= t:
                del self._restop_at[ax]
                if self._rel_sent.get(ax) == 0:
                    other = {Axis.PAN: Axis.TILT, Axis.TILT: Axis.PAN}.get(ax)
                    if other is not None and self._shared_pantilt(cam) and self._rel_sent.get(other):
                        if ax in self._restop_pair:
                            # this axis ran together with the other one (smooth diagonal), so the
                            # other's START did not stop it: repeat its STOP, then the START again
                            cam.set_rel(ax, 0)
                            cam.set_rel(other, self._rel_sent[other])
                        self._restop_pair.discard(ax)
                        continue    # (after a single-axis move the other's START has stopped it already)
                    self._restop_pair.discard(ax)
                    self._send_stop(ax, force=True, schedule_repeat=False)

        moving = frozenset(ax for ax in MOVE_AXES if v[ax] != 0.0)
        if moving != self.state.moving:
            self.state = replace(self.state, moving=moving)
            self._emit()

    def _raw(self, cam: PTZCamera, axis: Axis, v: float) -> int:
        rng = cam.caps.relative.get(axis)
        return 0 if rng is None else rng.speed_to_raw(v)

    def _pulse(self, cam: PTZCamera, axis: Axis, v: float, now: float) -> float:
        """Emulate slow speeds on single-speed axes by pulse-width modulation."""
        rng = cam.caps.relative.get(axis)
        if v == 0.0:
            self._pulse_t0[axis] = None
            return 0.0
        if rng is None or rng.speed_bounds()[1] > 1:
            return v                                   # camera has real speed levels
        below = self.cfg.tracker_pulse_below if getattr(self, "_src", {}).get(axis) == TRACKER \
            else self.cfg.manual_pulse_below
        if below <= 0:
            self._pulse_t0[axis] = None
            return v
        full = max(0.05, below)
        a = abs(v)
        if a >= full:
            self._pulse_t0[axis] = None
            return v
        if self._pulse_t0[axis] is None:
            self._pulse_t0[axis] = now
        period = max(0.08, self.cfg.pulse_period_ms / 1000.0)
        on = max(self.cfg.pulse_min_on_ms / 1000.0, (a / full) * period)
        phase = (now - self._pulse_t0[axis]) % period
        return v if phase < on else 0.0

    def _rate_ok(self, axis: Axis, raw: int, now: float) -> bool:
        if raw == 0 or self._rel_sent.get(axis) in (None, 0):
            return True                          # stops and starts are never delayed
        return now - self._rel_time[axis] >= 1.0 / max(5, self.cfg.tick_hz)

    @staticmethod
    def _shared_pantilt(cam: PTZCamera) -> bool:
        """Pan and tilt share one control: the last relative command wins (UVC on Windows)."""
        caps = cam.caps
        return not caps.combined_pantilt and Axis.PAN in caps.relative and Axis.TILT in caps.relative

    def _share_axes(self, vp: float, vt: float, now: float) -> tuple[float, float]:
        """Pan and tilt share one control on this camera. Diagonals:
        "smooth"   = 8 directions. Near-diagonal pushes alternate the two axes' START commands every
                     few tens of ms, never a STOP in between: the PTZ Pro 2 then runs both motors at
                     once = one smooth diagonal (feel_test 2026-12-11: 98-100 % of frames move both
                     ways at 40-200 ms cycles; the old stop-between-slices "share" was the ladder).
                     Pushes closer to one axis move only that axis.
        "dominant" = always only the axis pushed most.
        Returns the axis values to command now; sets self._blend while alternating."""
        self._diag_switch_at = None
        self._blend = False
        if not (vp and vt):
            self._diag_t0 = None
            self._diag_axis = Axis.PAN if vp else Axis.TILT if vt else None
            return vp, vt
        ap, at = abs(vp), abs(vt)
        cur = self._diag_axis
        ratio = min(ap, at) / max(ap, at)
        was_blending = self._diag_t0 is not None
        diagonal = self.cfg.diagonal_mode != "dominant" and ratio >= (0.33 if was_blending else 0.41)
        if not diagonal:                                   # one axis (tan 22.5 deg = 0.41, with hysteresis)
            self._diag_t0 = None
            if cur == Axis.PAN:
                pick = Axis.TILT if at > ap * 1.3 else Axis.PAN      # hysteresis: no flip-flopping
            elif cur == Axis.TILT:
                pick = Axis.PAN if ap > at * 1.3 else Axis.TILT
            else:
                pick = Axis.PAN if ap >= at else Axis.TILT
        else:
            cycle = max(0.02, self.cfg.diagonal_cycle_ms / 1000.0)
            half = cycle / 2
            if self._diag_t0 is None:
                # keep the axis that is already moving for its slice, then switch
                self._diag_t0 = now if cur != Axis.TILT else now - half
            phase = (now - self._diag_t0) % cycle
            pick = Axis.PAN if phase < half else Axis.TILT
            self._diag_switch_at = now - phase + (half if pick == Axis.PAN else cycle)
            self._blend = True
        self._diag_axis = pick
        return (vp, 0.0) if pick == Axis.PAN else (0.0, vt)

    def _apply_rel_pantilt(self, cam: PTZCamera, vp: float, vt: float, now: float) -> None:
        vp, vt = self._pulse(cam, Axis.PAN, vp, now), self._pulse(cam, Axis.TILT, vt, now)
        self._blend = False
        if self._shared_pantilt(cam):
            vp, vt = self._share_axes(vp, vt, now)
        rp, rt = self._raw(cam, Axis.PAN, vp), self._raw(cam, Axis.TILT, vt)
        if self._blend:
            # smooth diagonal: send only the next axis's START (a STOP in between would brake both
            # motors). Both axes count as moving, so the final STOP + repeat STOP cover both.
            ax, r = (Axis.PAN, rp) if rp else (Axis.TILT, rt)
            if self._last_slice != (ax, r):
                cam.set_rel(ax, r)
                self._last_slice = (ax, r)
                self._rel_sent[ax] = r
                self._rel_time[ax] = now
                log.debug("rel diagonal slice %s=%d", ax.value, r)
            return
        was_blending, self._last_slice = self._last_slice is not None, None
        if (rp, rt) == (self._rel_sent[Axis.PAN], self._rel_sent[Axis.TILT]):
            return
        stopping = any(r == 0 and self._rel_sent[ax] for ax, r in ((Axis.PAN, rp), (Axis.TILT, rt)))
        if not stopping and not (self._rate_ok(Axis.PAN, rp, now) and self._rate_ok(Axis.TILT, rt, now)):
            self._last_slice = (Axis.PAN, None) if was_blending else None      # try again next tick
            return
        cam.set_rel_pantilt(rp, rt)
        log.debug("rel pan=%d tilt=%d", rp, rt)
        if stopping and was_blending:
            self._restop_pair.update(ax for ax, r in ((Axis.PAN, rp), (Axis.TILT, rt)) if r == 0)
        if stopping and rp == rt == 0 and self.cfg.double_stop and self._shared_pantilt(cam):
            self._restop_at[Axis.PAN] = self._restop_at[Axis.TILT] = now + 0.08      # both, always
        for ax, r in ((Axis.PAN, rp), (Axis.TILT, rt)):
            prev = self._rel_sent[ax]
            self._rel_sent[ax] = r
            self._rel_time[ax] = now
            if r == 0 and prev not in (None, 0) and self.cfg.double_stop:
                self._restop_at[ax] = now + 0.08
            if r == 0 and prev not in (None, 0):
                self._after_stop(cam, ax)

    def _apply_rel(self, cam: PTZCamera, axis: Axis, v: float, now: float) -> None:
        raw = self._raw(cam, axis, self._pulse(cam, axis, v, now))
        if raw == self._rel_sent[axis] or not self._rate_ok(axis, raw, now):
            return
        prev = self._rel_sent[axis]
        cam.set_rel(axis, raw)
        log.debug("rel %s=%d", axis.value, raw)
        self._rel_sent[axis] = raw
        self._rel_time[axis] = now
        if raw == 0 and prev not in (None, 0):
            if self.cfg.double_stop:
                self._restop_at[axis] = now + 0.08
            self._after_stop(cam, axis)

    def _after_stop(self, cam: PTZCamera, axis: Axis) -> None:
        """Optional 'hard stop': pin the absolute position where the camera is now."""
        if self.cfg.hard_stop and axis in cam.caps.readable and axis in cam.caps.absolute:
            try:
                pos = cam.get_abs(axis)
                if pos is not None:
                    self._set_abs(cam, axis, pos)
            except Exception:  # noqa: BLE001
                log.debug("hard stop failed on %s", axis.value)
        self._abs_pos[axis] = None    # resync absolute stepping from the real position next time

    def _set_abs(self, cam: PTZCamera, axis: Axis, value: int) -> None:
        # a pending repeat-STOP must not interrupt an absolute move (UVC cameras may halt)
        self._restop_at.pop(axis, None)
        cam.set_abs(axis, int(value))
        if axis == Axis.ZOOM and self._zoom_model is not None:
            self._zoom_model.command(int(value), self._clock())
            self._zoom_sent_at = self._clock()
            self._zoom_resync.clear()            # the app has taken over from a preset's own zoom
        log.debug("abs %s=%d", axis.value, int(value))
        self._abs_sent[axis] = int(value)

    def _send_stop(self, axis: Axis, force: bool = False, schedule_repeat: bool = True) -> None:
        cam = self._cam
        if cam is None or axis not in cam.caps.relative:
            return
        if not force and self._rel_sent.get(axis) == 0:
            return
        self._last_slice = None          # a diagonal after this STOP must start both axes again
        if axis in (Axis.PAN, Axis.TILT) and cam.caps.combined_pantilt and \
                self.state.modes.get(Axis.PAN) == "relative" and self.state.modes.get(Axis.TILT) == "relative":
            other = Axis.TILT if axis == Axis.PAN else Axis.PAN
            o = self._rel_sent.get(other) or 0
            cam.set_rel_pantilt(0 if axis == Axis.PAN else o, 0 if axis == Axis.TILT else o)
        else:
            cam.set_rel(axis, 0)
        self._rel_sent[axis] = 0
        self._rel_time[axis] = self._clock()
        if schedule_repeat and self.cfg.double_stop:
            self._restop_at[axis] = self._clock() + 0.08

    def _apply_abs(self, cam: PTZCamera, axis: Axis, v: float, dt: float) -> None:
        if v == 0.0:
            return
        rng = cam.caps.absolute[axis]
        if self._abs_pos[axis] is None:
            cur = cam.get_abs(axis) if axis in cam.caps.readable else None
            self._abs_pos[axis] = float(cur if cur is not None else rng.default)
        lo, hi = self._limits(axis, rng)
        rate = rng.span / max(0.5, self.cfg.abs_full_sweep_s)
        pos = self._abs_pos[axis] + v * rate * dt
        pos = max(lo, min(hi, pos))
        self._abs_pos[axis] = pos
        target = rng.clamp(pos)
        if target != self._abs_sent[axis]:
            self._set_abs(cam, axis, target)
            self._abs_sent[axis] = target

    # ---- absolute-only zoom (PTZ Pro 2) ---------------------------------------------------
    # Buttons, wheel, slider, presets and Auto Zoom only set a GOAL; _drive_zoom takes the lens there:
    # one smooth native move where the camera obeys at once, and a chain of short hops inside the
    # "sticky" wide zone (< ~475), where a moving lens ignores new targets until it stops. Each hop
    # is handed to the camera while the one before is still running, so the chain is as smooth as one
    # move (measured), yet a release or STOP takes effect within one hop.
    def _forget_zoom_goal(self) -> None:
        self._zoom_goal: Optional[float] = None
        self._zoom_press = 0                     # direction of the zoom button being held
        self._zoom_held = False                  # that press is a hold by now, not a click
        self._zoom_hold_at = NEG_INF
        self._zoom_auto = False                  # the tracker is zooming
        self._zoom_clicks = 0
        self._zoom_sent_at = NEG_INF
        self._zoom_entry: Optional[float] = None

    def _apply_zoom(self, cam: PTZCamera, v: float, src: str, now: float, dt: float) -> None:
        m = self._zoom_model
        m.update(now)
        rng = cam.caps.absolute[Axis.ZOOM]
        lo, hi = self._limits(Axis.ZOOM, rng)
        lo, hi = max(lo, rng.min), min(hi, rng.max)
        d = 0 if v == 0 else (1 if v > 0 else -1)
        with self._lock:
            clicks, self._zoom_clicks = self._zoom_clicks, 0
        if clicks:
            self._zoom_step(m, rng, lo, hi, clicks)
        if d and src != TRACKER and self.cfg.zoom_glide:              # a zoom button is down
            lease = self._eff_lease.get(Axis.ZOOM)
            self._zoom_auto = False
            if d != self._zoom_press:
                self._zoom_press, self._zoom_held, self._zoom_hold_at = d, False, now
                if lease is not None and lease.tap and self.cfg.tap_hold_ms > 0 and self.cfg.zoom_tap_pct > 0:
                    self._zoom_step(m, rng, lo, hi, d)                # a click, or a hold's first moment
                    self._zoom_hold_at = lease.started + self.cfg.tap_hold_ms / 1000.0
            if now >= self._zoom_hold_at:
                self._zoom_held = True
                end = hi if d > 0 else lo
                self._zoom_goal = end if (end - m.pos) * d > 0.5 else None
        else:
            if self._zoom_press:                                      # released
                if self._zoom_held:
                    self._stop_zoom(cam, now)
                self._zoom_press, self._zoom_held = 0, False          # (a click's step just finishes)
            if d:                                                     # Auto Zoom: follow a moving goal
                at = self._abs_pos[Axis.ZOOM]
                if not self._zoom_auto or at is None or abs(at - m.pos) > rng.span * 0.1:
                    self._abs_pos[Axis.ZOOM] = m.target if m.locked() else m.pos
                    self._zoom_auto = True
                rate = rng.span / max(0.5, self.cfg.abs_full_sweep_s)
                self._abs_pos[Axis.ZOOM] = max(lo, min(hi, self._abs_pos[Axis.ZOOM] + v * rate * dt))
                self._zoom_goal = rng.clamp(self._abs_pos[Axis.ZOOM])
            elif self._zoom_auto:
                self._zoom_auto = False
                self._stop_zoom(cam, now)
        self._drive_zoom(cam, now)

    def _zoom_step(self, m: ZoomModel, rng: Range, lo: float, hi: float, clicks: int) -> None:
        """Zoom clicks: zoom_tap_pct % more/less magnification each; quick clicks add up."""
        d = 1 if clicks > 0 else -1
        ahead = self._zoom_goal if self._zoom_goal is not None else m.target
        base = ahead if (ahead - m.pos) * d > 0 else m.target if m.locked() else m.pos
        p = self.cfg.zoom_tap_pct / 100.0
        if rng.min > 0:                          # units ~ magnification (PTZ Pro 2: 100 = 1x, 1000 = 9.5x)
            tgt = base * (1 + p) ** clicks
        else:
            tgt = base + clicks * p * rng.span
        if abs(tgt - base) < max(2, rng.step):
            tgt = base + d * max(2, rng.step)
        tgt = rng.clamp(max(lo, min(hi, round(tgt))))
        if (tgt - base) * d > 0.5:               # else: at the end of the (allowed) range already
            self._zoom_goal = tgt
            log.debug("zoom click %+d -> %d", clicks, tgt)

    def _next_zoom_target(self, m: ZoomModel, start: float, goal: float) -> float:
        """The next target on the way from ``start`` (where the lens is free to move on) to the goal."""
        sticky = self._zoom_sticky
        if not sticky:
            return goal
        hop = max(0.2, self.cfg.zoom_hop_s)
        if goal > start:
            if start >= sticky - 1:
                return goal                      # above the zone: one move
            end = m.hop_target(start, 1, hop)
            return goal if end >= min(goal, sticky) - 3 else end
        if goal >= sticky - 1:
            return goal
        if start > sticky + 1:                   # on the way down into the zone ...
            if m.travel(start, sticky) > ZOOM_QUEUE_S:
                return sticky                    # ... its edge first (the lens can still be stopped)
            start = sticky
        return max(goal, m.hop_target(start, -1, hop))

    def _drive_zoom(self, cam: PTZCamera, now: float) -> None:
        goal, m, sticky = self._zoom_goal, self._zoom_model, self._zoom_sticky
        if goal is None:
            return
        if abs(goal - m.heading()) < 0.5:
            if m.settled() and not self._zoom_press and not self._zoom_auto:
                self._zoom_goal = None           # arrived
            return
        if now - self._zoom_sent_at < ZOOM_SEND_S and not m.settled():
            return
        if m.locked():
            if m.target >= sticky:               # leaves the zone by itself; what then?
                tgt = max(goal, sticky + 5)
            elif m.eta(now) > ZOOM_QUEUE_S and m.pending is None:
                return                           # too early to queue the next hop
            else:
                tgt = self._next_zoom_target(m, m.target, goal)
        else:
            tgt = self._next_zoom_target(m, m.pos, goal)
        tgt = cam.caps.absolute[Axis.ZOOM].clamp(tgt)
        if abs(tgt - m.heading()) >= 0.5:
            if sticky and not m.locked() and tgt < sticky < m.pos:
                self._zoom_entry = float(tgt)    # first hop into the zone
            self._set_abs(cam, Axis.ZOOM, tgt)

    def _stop_zoom(self, cam: PTZCamera, now: float) -> None:
        """Zoom button released, STOP, Auto Zoom done: rest as soon as the camera can."""
        m, sticky = self._zoom_model, self._zoom_sticky
        entry = self._zoom_entry
        self._forget_zoom_goal()
        m.update(now)
        rng = cam.caps.absolute[Axis.ZOOM]
        stop_at = None
        if m.locked():
            if m.target >= sticky:               # it can obey only when it leaves the zone: stop there
                stop_at = min(m.target, sticky + 5)
            elif m.pending is not None:
                # cancel the queued hop, finish the running one - unless the camera may already be in
                # the queued one (the running hop ends right now, or it is the first after entering
                # the zone, where timing is least certain): a target behind the lens would make the
                # picture zoom back, so then that one short hop is left to finish
                unsure = m.eta(now) <= ZOOM_KEEP_S or m.target == entry
                stop_at = m.target if not unsure else min(m.pending, sticky + 5)
        elif not m.settled():
            stop_at = m.predict(now, self._stop_lead())
            if sticky and m.target < sticky:
                stop_at = None                   # entering the zone this instant: same reason
        if stop_at is not None and abs(stop_at - m.heading()) >= 0.5:
            self._set_abs(cam, Axis.ZOOM, rng.clamp(stop_at))
            self._abs_pos[Axis.ZOOM] = float(stop_at)

    def _run_goto(self, cam: PTZCamera, plan: _GotoPlan, now: float) -> None:
        t = (now - plan.t0) / plan.duration if plan.duration > 0 else 1.0
        k = smoothstep(t)
        for ax, tgt in plan.target.items():
            val = int(round(plan.start[ax] + (tgt - plan.start[ax]) * k))
            if val != self._abs_sent.get(ax):
                self._set_abs(cam, ax, val)
                self._abs_sent[ax] = val
                self._abs_pos[ax] = float(val)
        if t >= 1.0:
            with self._lock:
                if self._goto is plan:
                    self._goto = None
            if not plan.future.done():
                plan.future.set_result(True)

    def _cancel_goto(self, why: str) -> None:
        plan, self._goto = self._goto, None
        if plan is not None and not plan.future.done():
            plan.future.set_result(False)
            log.debug("goto cancelled: %s", why)

    # ---- state polling ---------------------------------------------------------------------
    def _poll(self, now: float) -> None:
        if now < self._next_poll:
            return
        cam = self._cam
        assert cam is not None
        zooming = self._zoom_model is not None and not self._zoom_model.settled()
        self._next_poll = now + (0.1 if zooming else 0.15 if self.state.moving else 0.5)
        pos = dict(self.state.positions)
        for ax in cam.caps.readable:
            try:
                pos[ax] = cam.get_abs(ax)
            except Exception:  # noqa: BLE001
                pos[ax] = None
        zn = zt = None
        zr = cam.caps.absolute.get(Axis.ZOOM)
        if self._zoom_model is not None:
            pos[Axis.ZOOM] = int(round(self._zoom_model.update(now)))
            zn = self._zoom_model.normalized()
            zt = int(round(self._zoom_model.heading() if self._zoom_goal is None else self._zoom_goal))
        elif zr is not None and pos.get(Axis.ZOOM) is not None:
            zn = max(0.0, min(1.0, zr.normalize(pos[Axis.ZOOM])))
        elif zr is not None and self._abs_pos.get(Axis.ZOOM) is not None:
            zn = max(0.0, min(1.0, zr.normalize(self._abs_pos[Axis.ZOOM])))
        if pos != self.state.positions or zn != self.state.zoom_norm or zt != self.state.zoom_target:
            self.state = replace(self.state, positions=pos, zoom_norm=zn, zoom_target=zt)
            self._emit()

    def _emit(self) -> None:
        for fn in list(self._listeners):
            try:
                fn(self.state)
            except Exception:  # noqa: BLE001
                log.exception("state listener failed")
