"""TrackingEngine: frames -> people -> target -> pan/tilt/zoom speeds (worker thread).

The engine never talks to the camera directly; it leases velocities from the
MotionController with source="tracker" and a short TTL, so if this thread stalls or
crashes the camera stops by itself (watchdog) and manual input always wins.
"""
from __future__ import annotations

import logging
import threading
import time
from dataclasses import dataclass, field
from typing import Callable, Optional

import numpy as np

from ..camera.base import Axis
from ..config import TrackingSettings, VideoSettings
from ..motion.controller import TRACKER, MotionController
from ..video.sources import FrameSource, RateLimiter, create_source
from . import appearance
from .framing import AutoFramer
from .target import LockState, TargetLock
from .tracker import MultiTracker, Track

log = logging.getLogger(__name__)


@dataclass
class TrackView:
    id: int
    box: tuple
    is_target: bool


@dataclass
class TrackingSnapshot:
    frame: Optional[np.ndarray] = None
    tracks: list = field(default_factory=list)       # [TrackView]
    state: str = LockState.IDLE.value
    target_id: Optional[int] = None
    fps: float = 0.0
    source: str = ""
    detector: str = ""
    error: str = ""
    events: list = field(default_factory=list)
    command: tuple = (0.0, 0.0, 0.0)


class FrameReader:
    """Fetches pictures in its own thread, so the next one is on its way while the last one is being
    analysed (one after the other, OBS + detection only reached ~13 pictures per second)."""

    def __init__(self, source: FrameSource, fps: float):
        self.source = source
        self._limiter = RateLimiter(fps)
        self._cond = threading.Condition()
        self._frame: Optional[np.ndarray] = None
        self._error: Optional[Exception] = None
        self._quit = False
        self.read_s = 0.0                      # average time one picture takes
        self._thread = threading.Thread(target=self._run, name="ptz-frames", daemon=True)
        self._thread.start()

    def _run(self) -> None:
        while not self._quit:
            self._limiter.wait()
            t = time.monotonic()
            try:
                frame = self.source.read()
            except Exception as e:  # noqa: BLE001
                with self._cond:
                    self._error = e
                    self._cond.notify()
                return
            took = time.monotonic() - t
            if frame is None:
                time.sleep(0.05)
                continue
            self.read_s += 0.1 * (took - self.read_s) if self.read_s else took
            with self._cond:
                self._frame = frame            # only the newest picture counts
                self._cond.notify()

    def next(self, timeout: float = 0.5) -> Optional[np.ndarray]:
        """The newest picture that wasn't returned yet (None = none arrived); raises read errors."""
        with self._cond:
            if self._frame is None and self._error is None:
                self._cond.wait(timeout)
            frame, self._frame = self._frame, None
            if frame is None and self._error is not None:
                raise self._error
            return frame

    def stop(self) -> None:
        self._quit = True
        self._thread.join(4.0)                 # (an OBS request gives up after 3 s)


class TrackingEngine:
    def __init__(self, controller: MotionController, video: VideoSettings, tracking: TrackingSettings,
                 source_factory: Callable[[VideoSettings], Optional[FrameSource]] = None,
                 detector_factory: Callable[[TrackingSettings, VideoSettings], object] = None):
        self.ctrl = controller
        self.video = video
        self.cfg = tracking
        self._source_factory = source_factory or (lambda v: create_source(v, controller.state.name))
        self._detector_factory = detector_factory or _default_detector
        self.tracker = MultiTracker()
        self.lock = TargetLock(tracking)
        self.framer = AutoFramer(tracking)
        self.track_enabled = False
        self.zoom_enabled = False
        self.preview_wanted = False
        self._listeners: list[Callable[[TrackingSnapshot], None]] = []
        self._cmd_lock = threading.Lock()
        self._pending: list[Callable[[list[Track]], None]] = []
        self._thread: Optional[threading.Thread] = None
        self._quit = False
        self._reconfigure = True
        self._source: Optional[FrameSource] = None
        self._reader: Optional[FrameReader] = None
        self._detector = None
        self._last_frame_t: Optional[float] = None
        self._kick = threading.Event()

    # ------------------------------------------------------------------ control
    def add_listener(self, fn: Callable[[TrackingSnapshot], None]) -> None:
        self._listeners.append(fn)

    def start(self) -> None:
        self._thread = threading.Thread(target=self._run, name="ptz-tracking", daemon=True)
        self._thread.start()

    def shutdown(self) -> None:
        self._quit = True
        self._kick.set()
        if self._thread is not None:
            self._thread.join(2.0)

    def configure(self, video: VideoSettings, tracking: TrackingSettings) -> None:
        self.video, self.cfg = video, tracking
        self.lock.cfg = tracking
        self.framer.cfg = tracking
        self._reconfigure = True
        self._kick.set()

    def set_tracking(self, on: bool) -> None:
        self.track_enabled = on
        if not on:
            self.ctrl.stop(source=TRACKER)
            self.framer.reset()
        elif self.lock.state == LockState.IDLE:
            pass   # auto-pick happens on the next frame if enabled

    def set_auto_zoom(self, on: bool) -> None:
        self.zoom_enabled = on
        if not on:
            self.ctrl.stop(Axis.ZOOM, source=TRACKER)

    def _queue(self, fn: Callable[[list[Track]], None]) -> None:
        with self._cmd_lock:
            self._pending.append(fn)

    def select_at(self, x: float, y: float) -> None:
        self._queue(lambda tracks: self.lock.select_at(x, y, tracks))

    def select_id(self, track_id: int) -> None:
        self._queue(lambda tracks: self.lock.select_id(track_id, tracks))

    def cycle(self, direction: int = 1) -> None:
        self._queue(lambda tracks: self.lock.cycle(tracks, direction))

    def clear_target(self) -> None:
        def _clr(_tracks):
            self.lock.clear()
            self.ctrl.stop(source=TRACKER)
            self.framer.reset()
        self._queue(_clr)

    @property
    def active(self) -> bool:
        return self.track_enabled or self.zoom_enabled or self.preview_wanted

    # ------------------------------------------------------------------ loop
    def _open(self) -> None:
        self._close()
        self._source = self._source_factory(self.video)
        if self._source is None:
            return
        self._source.open()
        self._detector = self._detector_factory(self.cfg, self.video)
        self.tracker.reset()
        self._reader = FrameReader(self._source, self.video.fps)
        log.info("Tracking source: %s, detector: %s", self._source.describe(),
                 getattr(self._detector, "backend", "?"))

    def _close(self) -> None:
        if self._reader is not None:
            self._reader.stop()
            self._reader = None
        if self._source is not None:
            try:
                self._source.close()
            except Exception:  # noqa: BLE001
                pass
        self._source = None

    def _run(self) -> None:
        fps_t, fps_n, fps = time.monotonic(), 0, 0.0
        find_s, report_t = 0.0, time.monotonic()
        error = ""
        while not self._quit:
            if not self.active:
                if not self._reconfigure or error:
                    error = ""
                    self._emit(TrackingSnapshot(state=self.lock.state.value))   # clears old warnings
                self._close()
                self._reconfigure = True
                time.sleep(0.2)
                continue
            if self._reconfigure:
                self._reconfigure = False
                try:
                    self._open()
                    error = ""
                except Exception as e:  # noqa: BLE001
                    error = str(e)
                    log.warning("Tracking source error: %s", e)
                    self._close()
                    self._emit(TrackingSnapshot(error=error, state=self.lock.state.value))
                    self._sleep(3.0)
                    self._reconfigure = True
                    continue
            if self._source is None:
                self._emit(TrackingSnapshot(error="Auto Track needs to see the camera picture. Choose where it "
                                                  "comes from in ⚙ Settings › Tracking video (OBS recommended).",
                                            state=self.lock.state.value))
                self._sleep(1.0)
                self._reconfigure = True
                continue
            try:
                frame = self._reader.next()
            except Exception as e:  # noqa: BLE001
                log.warning("Frame read failed: %s", e)
                self.ctrl.stop(source=TRACKER)
                self._emit(TrackingSnapshot(error=str(e), state=self.lock.state.value))
                self._reconfigure = True
                self._sleep(2.0)
                continue
            if frame is None:
                continue
            began = time.monotonic()
            try:
                snap = self.process(frame, began)
            except Exception as e:  # noqa: BLE001
                log.exception("Tracking step failed")
                self.ctrl.stop(source=TRACKER)
                snap = TrackingSnapshot(frame=frame, error=str(e))
            fps_n += 1
            now = time.monotonic()
            find_s += 0.1 * (now - began - find_s) if find_s else now - began
            if now - fps_t >= 1.0:
                fps, fps_n, fps_t = fps_n / (now - fps_t), 0, now
            if now - report_t >= 30.0:
                report_t = now
                log.info("Tracking: %.1f pictures/s (getting a picture %.0f ms, finding people %.0f ms)",
                         fps, self._reader.read_s * 1000, find_s * 1000)
            snap.fps = fps
            snap.source = self._source.describe() if self._source else ""
            snap.detector = getattr(self._detector, "backend", "")
            snap.error = snap.error or error or getattr(self._source, "warning", "")
            self._emit(snap)
        self._close()
        self.ctrl.stop(source=TRACKER)

    def _sleep(self, s: float) -> None:
        """Sleep, but wake early on quit or when settings change."""
        self._kick.clear()
        end = time.monotonic() + s
        while not self._quit and time.monotonic() < end:
            if self._kick.wait(0.1):
                break

    def process(self, frame: np.ndarray, now: float) -> TrackingSnapshot:
        """One tracking step on a frame (public for tests and offline replays)."""
        dets = [d for d in self._detector.detect(frame) if (d.box[3] - d.box[1]) >= self.cfg.min_person_height * 0.6]
        feats = [appearance.describe(frame, d.box) for d in dets]
        # expected image shift from our own pan/tilt motion helps keep IDs stable
        tracks = self.tracker.update([d.box for d in dets], feats, now, [d.score for d in dets])
        with self._cmd_lock:
            pending, self._pending = self._pending, []
        for fn in pending:
            fn(tracks)

        target = self.lock.update(tracks, now, auto_pick=self.track_enabled and self.cfg.auto_pick)
        dt = 0.0 if self._last_frame_t is None else min(0.5, now - self._last_frame_t)
        self._last_frame_t = now
        lost_for = 0.0 if self.lock.lost_since is None else now - self.lock.lost_since
        cmd = (0.0, 0.0, 0.0)
        if self.track_enabled or self.zoom_enabled:
            if self.ctrl.manual_active():
                self.framer.reset()
            else:
                vel = (0.0, 0.0) if target is None else (float(target.vel[0] + target.vel[2]) / 2,
                                                         float(target.vel[1] + target.vel[3]) / 2)
                fc = self.framer.update(None if target is None else target.box, self.lock.state, lost_for,
                                        self.ctrl.state.zoom_norm, dt, now, self.zoom_enabled, vel,
                                        one_speed=self.ctrl.single_speed(Axis.PAN))
                ttl = max(0.5, 3.0 / max(1.0, self.video.fps))
                if self.track_enabled:
                    for axis, v, secs in ((Axis.PAN, fc.pan, fc.pan_s), (Axis.TILT, fc.tilt, fc.tilt_s)):
                        if v is not None:            # None = a timed step is running: leave it alone
                            self.ctrl.set_velocity(axis, v, TRACKER, secs or ttl, timed=bool(secs))
                if self.zoom_enabled:
                    self.ctrl.set_velocity(Axis.ZOOM, fc.zoom, TRACKER, ttl)
                if fc.go_home:
                    self._go_home()
                cmd = (fc.pan or 0.0, fc.tilt or 0.0, fc.zoom)
        views = [TrackView(t.id, tuple(float(v) for v in t.box), t.id == self.lock.target_id)
                 for t in tracks if t.visible() and t.confirmed(self.tracker.min_hits)]
        return TrackingSnapshot(frame=frame, tracks=views, state=self.lock.state.value,
                                target_id=self.lock.target_id, events=list(self.lock.events[-5:]),
                                command=cmd)

    def _go_home(self) -> None:
        cb = getattr(self, "on_go_home", None)
        if cb:
            cb()

    def _emit(self, snap: TrackingSnapshot) -> None:
        for fn in list(self._listeners):
            try:
                fn(snap)
            except Exception:  # noqa: BLE001
                log.exception("tracking listener failed")


def _default_detector(cfg: TrackingSettings, video: VideoSettings):
    if (video.source or "").lower() == "mock":
        from ..video.sim import SimDetector
        return SimDetector()
    from .detector import PersonDetector
    return PersonDetector(cfg.detector, cfg.confidence)
