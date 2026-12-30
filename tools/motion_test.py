"""Hardware test of the app's own motion code, measured from the camera's video.

    python tools/motion_test.py [--diag] [--zoom] [--lead-in S] [--lead-out S]

Drives the real MotionController (the same code the app uses) and watches the picture:
  --diag  diagonal moves on cameras whose pan/tilt share one control ("smooth" at a few cycle
          lengths vs "dominant"): picture speed, how often the picture stands still,
          drift after release. Every move is reversed, so the camera ends where it started.
  --clicks  the app's click-vs-hold: clicks of 50..220 ms must all move ONE Step-slider step
          (same size), holds move continuously; reports picture px per click.
  --zoom  zoom glide: hold zoom in/out for different times, release, and measure (by feature
          matching) how far the picture keeps zooming after release. Reports the stop error in
          seconds of lens travel: + = stopped late (overshoot), - = stopped early (lens reverses).
          New lead = old lead - error.
Needs the camera video free (close OBS/Zoom/Camera app). Writes data/logs/motiontest-latest.txt
and CSV files next to it.
"""
from __future__ import annotations

import argparse
import math
import statistics
import sys
import threading
import time
import traceback
from collections import deque
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from ptzcontrol.camera.base import Axis  # noqa: E402
from ptzcontrol.paths import config_path, log_dir  # noqa: E402

LINES: list[str] = []


def out(s: str = "") -> None:
    print(s, flush=True)
    LINES.append(str(s))


class Grabber(threading.Thread):
    """Reads frames continuously; keeps (monotonic time, gray 640x360) for analysis."""

    def __init__(self, index: int):
        super().__init__(daemon=True)
        import cv2
        self.cv2 = cv2
        self.cap = cv2.VideoCapture(index, cv2.CAP_DSHOW)
        if not self.cap.isOpened():
            raise RuntimeError("camera video busy or unavailable (close OBS/Zoom/Camera)")
        self.cap.set(cv2.CAP_PROP_FRAME_WIDTH, 640)
        self.cap.set(cv2.CAP_PROP_FRAME_HEIGHT, 360)
        self.cap.set(cv2.CAP_PROP_FPS, 30)
        self.frames: deque = deque(maxlen=30 * 40)
        self.quit = False

    def run(self) -> None:
        cv2 = self.cv2
        while not self.quit:
            ok, f = self.cap.read()
            if not ok:
                time.sleep(0.01)
                continue
            t = time.monotonic()
            g = cv2.cvtColor(cv2.resize(f, (640, 360)), cv2.COLOR_BGR2GRAY)
            self.frames.append((t, g))

    def window(self, t0: float, t1: float) -> list:
        return [(t, g) for t, g in list(self.frames) if t0 <= t <= t1]

    def close(self) -> None:
        self.quit = True
        self.join(2)
        self.cap.release()


# ------------------------------------------------------------------ helpers
def hold(ctrl, seconds: float, pan=0.0, tilt=0.0, zoom=0.0) -> tuple[float, float]:
    t0 = time.monotonic()
    while time.monotonic() - t0 < seconds:
        if pan or tilt:
            ctrl.move(pan, tilt)
        if zoom:
            ctrl.set_velocity(Axis.ZOOM, zoom, tap=True)     # like the panel's - / + buttons
        time.sleep(0.04)
    t1 = time.monotonic()
    ctrl.release()
    return t0, t1


def wait_connected(ctrl, timeout=15.0) -> bool:
    t0 = time.monotonic()
    while time.monotonic() - t0 < timeout:
        if ctrl.state.connected:
            return True
        time.sleep(0.1)
    return False


def shifts(cv2, frames) -> list[tuple[float, float, float]]:
    """(t, dx, dy) picture shift between consecutive frames, in 320x180 pixels."""
    import numpy as np
    res = []
    win = None
    prev = None
    for t, g in frames:
        a = cv2.resize(g, (320, 180)).astype(np.float32)
        if win is None:
            win = cv2.createHanningWindow((320, 180), cv2.CV_32F)
        if prev is not None:
            (dx, dy), _r = cv2.phaseCorrelate(prev, a, win)
            res.append((t, float(dx), float(dy)))
        prev = a
    return res


class Scaler:
    def __init__(self, cv2):
        self.cv2 = cv2
        self.orb = cv2.ORB_create(1500)
        self.bf = cv2.BFMatcher(cv2.NORM_HAMMING, crossCheck=True)
        self._ref = None

    def set_ref(self, g) -> bool:
        k, d = self.orb.detectAndCompute(g, None)
        self._ref = (k, d) if d is not None and len(k) >= 20 else None
        return self._ref is not None

    def scale(self, g):
        """Picture scale of g relative to the reference frame (>1 = more zoomed in)."""
        import numpy as np
        if self._ref is None:
            return None
        k1, d1 = self._ref
        k2, d2 = self.orb.detectAndCompute(g, None)
        if d2 is None or len(k2) < 20:
            return None
        m = self.bf.match(d1, d2)
        if len(m) < 15:
            return None
        src = np.float32([k1[x.queryIdx].pt for x in m])
        dst = np.float32([k2[x.trainIdx].pt for x in m])
        M, inl = self.cv2.estimateAffinePartial2D(src, dst, method=self.cv2.RANSAC, ransacReprojThreshold=2.0)
        if M is None or inl is None or int(inl.sum()) < 12:
            return None
        return math.hypot(M[0, 0], M[1, 0])


# ------------------------------------------------------------------ diagonal test
def diag_tests(ctrl, grab, csv_rows) -> None:
    cv2 = grab.cv2
    out("\n== Diagonals (pan+tilt together) ==")
    out(f"shared pan/tilt control: {not ctrl.state.caps.combined_pantilt}")
    ctrl.set_absolute(Axis.ZOOM, 100).result(10)
    time.sleep(8.5)
    cases = [("pan only", None, 0, 1.0, 0.0), ("tilt only", None, 0, 0.0, 1.0),
             ("smooth 40ms", "smooth", 40, 1.0, 1.0), ("smooth 80ms", "smooth", 80, 1.0, 1.0),
             ("smooth 200ms", "smooth", 200, 1.0, 1.0), ("smooth 80ms 2:1", "smooth", 80, 1.0, 0.5),
             ("dominant", "dominant", 80, 1.0, 1.0)]
    out(f"{'case':18} {'px/s pan':>9} {'px/s tilt':>9} {'still%':>7} {'both%':>6} {'drift':>6} {'back-err':>8} {'start pan/tilt s':>17}")
    for name, mode, cycle, vp, vt in cases:
        if mode:
            ctrl.cfg.diagonal_mode = mode
            ctrl.cfg.diagonal_cycle_ms = cycle
        res, starts = [], []
        for sgn in (1, -1):
            t0, t1 = hold(ctrl, 2.0, pan=sgn * vp, tilt=sgn * vt)
            time.sleep(1.6)
            fr = grab.window(t0 - 0.2, t1 + 1.6)
            sh = shifts(cv2, fr)
            for t, dx, dy in sh:
                csv_rows.append(f"diag {name} {sgn:+d},{t - t0:.3f},{dx:.2f},{dy:.2f}")
            during = [(dx, dy) for t, dx, dy in sh if t0 + 0.3 <= t <= t1]
            after = [(dx, dy) for t, dx, dy in sh if t1 + 0.5 <= t <= t1 + 1.6]
            tot = [(t, dx, dy) for t, dx, dy in sh]
            dur = max(0.1, t1 - t0 - 0.3)
            px = sum(abs(d[0]) for d in during) / dur
            py = sum(abs(d[1]) for d in during) / dur
            still = 100.0 * sum(1 for dx, dy in during if math.hypot(dx, dy) < 0.15) / max(1, len(during))
            both = 100.0 * sum(1 for dx, dy in during if abs(dx) > 0.2 and abs(dy) > 0.2) / max(1, len(during))
            drift = sum(math.hypot(dx, dy) for dx, dy in after)
            net = (sum(d[1] for d in tot), sum(d[2] for d in tot))
            res.append((px, py, still, both, drift, net))
            starts.append(tuple(next((t - t0 for t, *m in sh if t > t0 and abs(m[i]) > 0.3), float("nan"))
                                for i in (0, 1)))
        back = math.hypot(res[0][5][0] + res[1][5][0], res[0][5][1] + res[1][5][1])
        px, py, still, both, drift = (statistics.mean(r[i] for r in res) for i in range(5))
        out(f"{name:18} {px:9.1f} {py:9.1f} {still:6.0f}% {both:5.0f}% {drift:6.1f} {back:8.1f}   "
            + "  ".join(f"{a:.2f}/{b:.2f}" for a, b in starts))
    ctrl.cfg.diagonal_mode, ctrl.cfg.diagonal_cycle_ms = "smooth", 40
    out("still% = frames where the picture didn't move while held (jerkiness); both% = frames where it")
    out("moved on both axes at once; drift = px moved 0.5-1.6 s after release (should be ~0);")
    out("back-err = px between start and end after the move+reverse (dead-reckoning error).")


# ------------------------------------------------------------------ clicks (tap gate)
def click_tests(ctrl, grab, csv_rows) -> None:
    cv2 = grab.cv2
    out("\n== Clicks: press for N ms, release (app's click-vs-hold), wide zoom ==")
    out(f"tap_hold_ms={ctrl.cfg.tap_hold_ms}  step={ctrl.step_ms()} ms (Step slider {ctrl.cfg.speed})")
    ctrl.set_absolute(Axis.ZOOM, 100).result(10)
    time.sleep(8.5)
    out(f"{'axis':5} {'press ms':>8} {'px each click (5 clicks, alternating direction)':>48}")
    for axis in (Axis.PAN, Axis.TILT):
        for press_ms in (50, 120, 220):
            moved = []
            for i in range(5):
                sgn = 1 if i % 2 == 0 else -1
                wait_still(grab, 3.0, 0.4)
                t0 = time.monotonic()
                end = t0 + press_ms / 1000.0
                while time.monotonic() < end:          # heartbeat like the D-pad (every 100 ms)
                    ctrl.move(pan=sgn if axis == Axis.PAN else 0.0, tilt=sgn if axis == Axis.TILT else 0.0,
                              tap=True)
                    time.sleep(min(0.1, max(0.0, end - time.monotonic())))
                ctrl.release()
                time.sleep(1.2)
                sh = shifts(cv2, grab.window(t0 - 0.05, t0 + 1.4))
                d = sum(x[1] if axis == Axis.PAN else x[2] for x in sh)
                moved.append(d)
                csv_rows.append(f"click {axis.value} {press_ms},{i},{d:.2f},")
            out(f"{axis.value:5} {press_ms:8d}   " + "  ".join(f"{m:+6.1f}" for m in moved))
    out("Same size for every press length = clicks are one step; 0 = the camera ignored that click.")
    for i in range(4):                                   # corner arrows: both ways in one step?
        sgn = 1 if i % 2 == 0 else -1
        wait_still(grab, 3.0, 0.4)
        t0 = time.monotonic()
        ctrl.move(pan=sgn, tilt=sgn, tap=True)
        time.sleep(0.1)
        ctrl.release()
        time.sleep(1.3)
        sh = shifts(cv2, grab.window(t0 - 0.05, t0 + 1.4))
        first = [next((t - t0 for t, *m in sh if t > t0 and abs(m[k]) > 0.3), float("nan")) for k in (0, 1)]
        out(f"diagonal click {sgn:+d}: pan {sum(x[1] for x in sh):+6.1f} px, tilt {sum(x[2] for x in sh):+6.1f} px, "
            f"starts {first[0]:.2f} / {first[1]:.2f} s")


# ------------------------------------------------------------------ zoom calibration
def wait_still(grab, max_s: float = 8.0, quiet_s: float = 0.6) -> None:
    """Wait until the picture stops changing (lens settled)."""
    import numpy as np
    t0 = time.monotonic()
    still_since = None
    prev = None
    while time.monotonic() - t0 < max_s:
        time.sleep(0.1)
        if not grab.frames:
            continue
        g = grab.frames[-1][1][::4, ::4].astype(np.float32)
        if prev is not None:
            d = float(np.mean(np.abs(g - prev)))
            if d < 1.2:
                still_since = still_since or time.monotonic()
                if time.monotonic() - still_since >= quiet_s:
                    return
            else:
                still_since = None
        prev = g


def chain_log_scale(sc: "Scaler", frames, step: int = 1) -> list[tuple[float, float]]:
    """(t, ln scale relative to the first frame) by matching against keyframes."""
    out_: list = []
    if not frames or not sc.set_ref(frames[0][1]):
        return out_
    base = 0.0
    last_good = (frames[0][0], 0.0)
    out_.append(last_good)
    for t, g in frames[1::step]:
        s = sc.scale(g)
        if s is None:
            continue
        ls = base + math.log(s)
        out_.append((t, ls))
        if abs(math.log(s)) > math.log(1.2):        # new keyframe before the overlap gets small
            if sc.set_ref(g):
                base = ls
    return out_


INTERRUPT_CASES = [(100, 1000, 1.0, 250), (100, 1000, 2.5, 300), (100, 1000, 4.0, 450),
                   (500, 1000, 0.8, 650), (1000, 100, 1.0, 700), (1000, 100, 3.0, 400),
                   (300, 100, 0.8, 250), (100, 300, 0.0, 300)]


# can a target sent DURING the start delay (lens not moving yet) cancel the move? (in the zone)
QUICK_CASES = [(300, 100, 0.12, 300), (200, 400, 0.12, 200), (300, 100, 0.3, 300)]


def zoom_calibration(ctrl, grab) -> dict:
    """Measure the lens: magnification at fixed zoom values, then the trajectory of one full
    glide in each direction (what the app does while a zoom button is held)."""
    sc = Scaler(grab.cv2)
    out("\n== Zoom calibration (glide trajectory from video) ==")
    levels = [100, 115, 130, 150, 170, 200, 230, 270, 320, 380, 450, 530, 620, 720, 850, 1000]
    ctrl.set_absolute(Axis.ZOOM, 100).result(10)
    time.sleep(9.0)
    wait_still(grab)
    prev = grab.frames[-1][1]
    lm = {100: 0.0}
    prev_z = 100
    for z in levels[1:]:
        ctrl.set_absolute(Axis.ZOOM, z).result(10)
        time.sleep(0.5)
        wait_still(grab, 8.0)
        g = grab.frames[-1][1]
        sc.set_ref(prev)
        s = sc.scale(g)
        if s is None:
            out(f"  zoom {z}: no match against {prev_z} (scene too plain?) - calibration stopped")
            return {}
        lm[z] = lm[prev_z] + math.log(s)
        prev, prev_z = g, z
    zs = sorted(lm)
    out("  magnification: " + ", ".join(f"{z}:{math.exp(lm[z]):.2f}x" for z in zs))

    def z_of(l: float) -> float:              # invert ln-magnification -> zoom units
        pts = [(lm[z], z) for z in zs]
        if l <= pts[0][0]:
            return float(pts[0][1])
        for (l0, z0), (l1, z1) in zip(pts, pts[1:]):
            if l <= l1:
                return z0 + (z1 - z0) * (l - l0) / max(1e-9, l1 - l0)
        return float(pts[-1][1])

    def l_of(z: float) -> float:              # zoom units -> ln-magnification
        for z0, z1 in zip(zs, zs[1:]):
            if z <= z1:
                return lm[z0] + (lm[z1] - lm[z0]) * (z - z0) / (z1 - z0)
        return lm[zs[-1]]

    res: dict = {"magnification": {str(z): round(math.exp(lm[z]), 3) for z in zs}}
    for direction, start, end in (("in", 100, 1000), ("out", 1000, 100)):
        ctrl.set_absolute(Axis.ZOOM, start).result(10)
        time.sleep(9.0)
        wait_still(grab)
        t_cmd = time.monotonic()
        ctrl.set_absolute(Axis.ZOOM, end).result(10)
        t_cmd = (t_cmd + time.monotonic()) / 2
        time.sleep(10.5)
        fr = grab.window(t_cmd - 0.3, t_cmd + 10.5)
        traj = chain_log_scale(sc, fr)
        if len(traj) < 30:
            out(f"  glide {direction}: too few matched frames")
            continue
        l0 = lm[start]
        zt = [(t - t_cmd, z_of(l0 + l)) for t, l in traj]
        # monotonic clean-up
        clean, best = [], None
        for t, z in zt:
            if t < 0:
                continue
            best = z if best is None else (max(best, z) if direction == "in" else min(best, z))
            clean.append((t, best))
        moved = [t for t, z in clean if abs(z - start) > 4]
        lat = moved[0] if moved else 0.0
        done = next((t for t, z in clean if abs(z - end) < 8), clean[-1][0])
        knots = [[start if direction == "in" else 100, 0.0]]
        grid = levels[1:] if direction == "in" else [1100 - z for z in reversed(levels[:-1])]
        for gz in grid:
            target = gz if direction == "in" else 1100 - gz      # real zoom value
            hit = next((t for t, z in clean if (z >= target if direction == "in" else z <= target)), None)
            if hit is not None and hit - lat > knots[-1][1] + 0.01:
                knots.append([gz, round(hit - lat, 3)])
        out(f"  glide {direction}: start latency {lat:.2f} s, done after {done:.2f} s")
        out(f"    knots (seconds after the lens starts): {knots}")
        res[f"zoom_{direction}_knots"] = knots
        res[f"zoom_start_{direction}_s"] = round(lat, 3)
        res[f"trajectory_{direction}"] = [[round(t, 3), round(z, 1)] for t, z in clean[::3]]
    res["interrupt"] = interrupt_tests(ctrl, grab, sc, lm)
    ctrl.set_absolute(Axis.ZOOM, 100).result(10)
    time.sleep(8.0)
    return res


def interrupt_tests(ctrl, grab, sc, lm: dict) -> list:
    zs = sorted(lm)

    def z_of(l: float) -> float:
        pts = [(lm[z], z) for z in zs]
        if l <= pts[0][0]:
            return float(pts[0][1])
        for (l0, z0), (l1, z1) in zip(pts, pts[1:]):
            if l <= l1:
                return z0 + (z1 - z0) * (l - l0) / max(1e-9, l1 - l0)
        return float(pts[-1][1])

    def l_of(z: float) -> float:
        for z0, z1 in zip(zs, zs[1:]):
            if z <= z1:
                return lm[z0] + (lm[z1] - lm[z0]) * (z - z0) / (z1 - z0)
        return lm[zs[-1]]

    # interruption: does a new target take effect at once while the lens is moving?
    out("  interrupt tests (start -> far end, then a new target after a delay):")
    pre = []
    for start, far, after, new_t in (QUICK_CASES if "--quick" in sys.argv else INTERRUPT_CASES):
        ctrl.set_absolute(Axis.ZOOM, start).result(10)
        time.sleep(9.0)
        wait_still(grab)
        t_cmd = time.monotonic()
        ctrl.set_absolute(Axis.ZOOM, far).result(10)
        time.sleep(after)
        t_new = time.monotonic()
        if new_t != far:
            ctrl.set_absolute(Axis.ZOOM, new_t).result(10)
        time.sleep(10.0)
        fr = grab.window(t_cmd - 0.3, t_new + 10.0)
        traj = chain_log_scale(sc, fr)
        if len(traj) < 30:
            out(f"    {start}->{far}, {after}s, ->{new_t}: too few matched frames")
            continue
        zt = [(round(t - t_cmd, 2), round(z_of(l_of(start) + l))) for t, l in traj]
        at_new = min(zt, key=lambda p: abs(p[0] - (t_new - t_cmd)))[1]
        ext = max(zt, key=lambda p: p[1]) if far > start else min(zt, key=lambda p: p[1])
        final = zt[-1][1]
        line = (f"    {start}->{far}, after {after}s go {new_t}: lens {at_new} at the new command, "
                f"extreme {ext[1]} at {ext[0]}s, final {final}")
        out(line)
        pre.append({"start": start, "far": far, "after": after, "new": new_t, "at_new": at_new,
                    "extreme": ext, "final": final, "traj": zt[::3]})
    return pre


def interrupt_only(ctrl, grab) -> None:
    from ptzcontrol.camera import uvc_windows as U
    st = ctrl.state
    hints = next((q.get("motion", {}) for (v, p), q in U.MODEL_QUIRKS.items() if v in st.key and p in st.key), {})
    mag = hints.get("zoom_magnification") or {"100": 1.0, "1000": 10.0}
    lm = {int(z): math.log(m) for z, m in mag.items()}
    out("\n== Zoom interrupt tests ==")
    interrupt_tests(ctrl, grab, Scaler(grab.cv2), lm)


def apply_calibration(ctrl, cal: dict) -> None:
    from ptzcontrol.motion.zoom_model import ZoomCurve
    m = ctrl._zoom_model
    if m is None or "zoom_in_knots" not in cal or "zoom_out_knots" not in cal:
        return
    m.in_curve = ZoomCurve.from_knots(cal["zoom_in_knots"])
    m.out_curve = ZoomCurve.from_knots(cal["zoom_out_knots"])
    m.start_in_s = cal.get("zoom_start_in_s", 0.0)
    m.start_out_s = cal.get("zoom_start_out_s", 0.0)
    ctrl._zoom_lead_in = cal.get("zoom_start_in_s", ctrl._zoom_lead_in)
    ctrl._zoom_lead_out = cal.get("zoom_start_out_s", ctrl._zoom_lead_out)
    out(f"applied calibration: leads in={ctrl._zoom_lead_in} out={ctrl._zoom_lead_out}")


# ------------------------------------------------------------------ zoom test
def zoom_tests(ctrl, grab, csv_rows) -> None:
    cv2 = grab.cv2
    sc = Scaler(cv2)
    out("\n== Zoom glide stop accuracy ==")
    out(f"leads: in={getattr(ctrl, '_zoom_lead_in', '?')} out={getattr(ctrl, '_zoom_lead_out', '?')} s")
    out(f"{'case':16} {'model@rel':>9} {'stop cmd':>8} {'rate/s':>7} {'final':>7} {'extreme':>7} "
        f"{'err s':>6} {'units':>6} {'pause%':>6}")
    cases = [("in", 100, s) for s in (1.0, 2.5, 4.0, 5.5, 6.5, 7.5)] + \
            [("out", 1000, s) for s in (0.6, 1.5, 2.2, 3.5, 5.0)]
    errs: dict = {"in": [], "out": []}
    for direction, start, secs in cases:
        ctrl.set_absolute(Axis.ZOOM, start).result(10)
        time.sleep(9.0)
        d = 1.0 if direction == "in" else -1.0
        t0, t1 = hold(ctrl, secs, zoom=d)
        time.sleep(0.05)
        m = ctrl._zoom_model
        model_at_rel = m.pos if m else float("nan")
        time.sleep(4.0)
        stop_cmd = ctrl._abs_sent.get(Axis.ZOOM)
        # smoothness while held: share of frame steps where the picture did not zoom
        held = chain_log_scale(sc, grab.window(t0 + 0.6, t1))
        steps = [(b[1] - a[1]) / max(1e-3, b[0] - a[0]) for a, b in zip(held, held[1:])]
        pause = 100.0 * sum(1 for r in steps if abs(r) < 0.04) / max(1, len(steps))
        fr = grab.window(t1 - 0.8, t1 + 4.0)
        before = [(t, g) for t, g in fr if t <= t1]
        if not before or not sc.set_ref(before[-1][1]):
            out(f"{direction} {secs:4.1f}s: no usable reference frame (scene too plain?)")
            continue
        tr = before[-1][0]
        series = []
        for i, (t, g) in enumerate(fr):
            if t < t1 - 0.6 or (i % 2 and t > t1 + 1.5):
                continue
            s = sc.scale(g)
            if s is not None:
                series.append((t - tr, s))
                csv_rows.append(f"zoom {direction} {secs},{t - tr:.3f},{s:.4f},")
        pre = [(t, math.log(s)) for t, s in series if -0.5 <= t < -0.02]
        post = [s for t, s in series if t > 0]
        fin = [s for t, s in series if t >= 3.0]
        if len(pre) < 4 or not post or not fin:
            out(f"{direction} {secs:4.1f}s: too few matched frames")
            continue
        n = len(pre)
        mt = sum(t for t, _ in pre) / n
        ml = sum(l for _, l in pre) / n
        rate = sum((t - mt) * (l - ml) for t, l in pre) / max(1e-9, sum((t - mt) ** 2 for t, _ in pre))
        final = statistics.median(fin)
        extreme = max(post) if d > 0 else min(post)
        err = math.log(final) / rate if abs(rate) > 1e-3 else float("nan")
        units = model_at_rel * (final - 1.0)
        errs[direction].append(err)
        out(f"{direction:3} {secs:4.1f}s from {start:<4} {model_at_rel:9.0f} {str(stop_cmd):>8} {rate:7.3f} "
            f"{final:7.3f} {extreme:7.3f} {err:+6.2f} {units:+6.0f} {pause:5.0f}%")
    for k, v in errs.items():
        v = [e for e in v if not math.isnan(e)]
        if v:
            out(f"zoom {k}: mean stop error {statistics.mean(v):+.2f} s (median {statistics.median(v):+.2f})")
    out("err s: + = picture kept zooming after release (stopped late), - = stopped early (lens reverses).")
    out("Video latency (~0.1 s) shows up as a small + error; aim for 0..+0.15 s, never clearly negative.")
    ctrl.set_absolute(Axis.ZOOM, 100).result(10)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--diag", action="store_true")
    ap.add_argument("--zoom", action="store_true")
    ap.add_argument("--clicks", action="store_true")
    ap.add_argument("--interrupt", action="store_true", help="zoom interrupt tests only")
    ap.add_argument("--quick", action="store_true", help="with --interrupt: start-delay cancel cases only")
    ap.add_argument("--zoomcal", action="store_true",
                    help="measure the zoom glide trajectory, then re-run --zoom with it")
    ap.add_argument("--lead-in", type=float, default=None)
    ap.add_argument("--lead-out", type=float, default=None)
    args = ap.parse_args()
    if not (args.diag or args.zoom or args.zoomcal or args.interrupt or args.clicks):
        args.diag = args.zoom = True
    if sys.platform != "win32":
        out("Needs Windows + the camera.")
        return 1

    from ptzcontrol.camera import registry
    from ptzcontrol.camera import uvc_windows as U
    from ptzcontrol.config import load_config
    from ptzcontrol.motion.controller import MotionController

    cfg = load_config(config_path())
    out(f"motion_test  {time.strftime('%Y-%m-%d %H:%M:%S')}  speed={cfg.motion.speed}")
    ctrl = MotionController(cfg.camera, cfg.motion,
                            lambda: registry.create_camera(cfg.camera.backend, cfg.camera.device),
                            thread_init=registry.thread_init, thread_uninit=registry.thread_uninit)
    ctrl.start()
    grab = None
    csv_rows: list[str] = []
    try:
        if not wait_connected(ctrl):
            out(f"camera not connected: {ctrl.state.error}")
            return 2
        st = ctrl.state
        out(f"camera: {st.model}  modes: " + ", ".join(f"{a.value}={m}" for a, m in st.modes.items() if m))
        if args.lead_in is not None:
            ctrl._zoom_lead_in = args.lead_in
        if args.lead_out is not None:
            ctrl._zoom_lead_out = args.lead_out
        idx = next(i for i, d in enumerate(U.list_devices()) if d.name == st.name)
        grab = Grabber(idx)
        grab.start()
        time.sleep(1.5)
        if not grab.frames:
            out("no video frames (is another app using the camera?)")
            return 3
        if args.diag:
            diag_tests(ctrl, grab, csv_rows)
        if args.clicks:
            click_tests(ctrl, grab, csv_rows)
        if args.zoomcal:
            import json
            cal = zoom_calibration(ctrl, grab)
            if cal:
                (log_dir() / "zoomcal-latest.json").write_text(json.dumps(cal, indent=1), encoding="utf-8")
                apply_calibration(ctrl, cal)
        if args.zoom:
            zoom_tests(ctrl, grab, csv_rows)
        if args.interrupt:
            interrupt_only(ctrl, grab)
        return 0
    except Exception as e:  # noqa: BLE001
        out(f"ERROR: {e!r}\n{traceback.format_exc()}")
        return 9
    finally:
        try:
            ctrl.stop_all()
            time.sleep(0.3)
        finally:
            ctrl.shutdown()
            if grab is not None:
                grab.close()
            d = log_dir()
            (d / "motiontest-latest.txt").write_text("\n".join(LINES) + "\n", encoding="utf-8")
            if csv_rows:
                (d / "motiontest-latest.csv").write_text("case,t,dx_or_scale,dy\n" + "\n".join(csv_rows) + "\n",
                                                          encoding="utf-8")


if __name__ == "__main__":
    sys.exit(main())
