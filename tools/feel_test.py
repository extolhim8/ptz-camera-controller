"""Hardware "feel" measurements for the PTZ Pro 2, from the camera's own video.

    python tools/feel_test.py [--taps] [--steps] [--diag] [--sweep] [--zoomtaps]   (default: all)

Answers, with numbers instead of guesses:
  --taps      how far ONE quick tap moves (start, wait N ms, stop) for N = 0..130 ms, pan and
              tilt, at wide and full zoom -> the smallest nudge the camera can do.
  --steps     the Logitech step command (pan and tilt in ONE command): size, duration, and
              whether both axes move at the same time (a real diagonal).
  --diag      fast time-shared diagonals (pan/tilt alternated every few tens of ms): does the
              camera's inertia blend them into a smooth diagonal instead of a "ladder"?
  --sweep     hold pan from the left end to the right end (and back): is the pan speed the same
              everywhere?
  --sweep2    the same by feature matching (robust);  --ramp  can the pan speed-up be avoided?
  --zoomstop  can anything stop a moving lens in the wide zoom zone? pause between zoom hops
              (uses camera preset slot 7 as scratch)
  --follow    what Auto Track needs: command-to-picture delay, speed by zoom, slow phase after a pause
  --zoomchain  chains of short queued hops vs one glide; preset recall on a moving lens (slot 7)
  --zoomtaps  small absolute zoom targets (+/- 4..8 %): do they move a little and stop exactly?
The current view is saved in camera preset slot 8 first and recalled at the end.
Needs the camera video free (close OBS/Zoom/Camera app). Writes data/logs/feeltest-latest.txt.
"""
from __future__ import annotations

import argparse
import math
import statistics
import sys
import time
import traceback
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "tools"))

from motion_test import Grabber, Scaler, chain_log_scale, shifts, wait_still  # noqa: E402
from ptzcontrol.camera.base import Axis  # noqa: E402
from ptzcontrol.paths import log_dir  # noqa: E402

LINES: list[str] = []
W = 320.0          # shifts() works on 320x180 frames


def out(s: str = "") -> None:
    print(s, flush=True)
    LINES.append(str(s))


def sleep_until(t: float) -> None:
    """Precise wait (Windows sleep granularity can be ~1-15 ms)."""
    while True:
        left = t - time.perf_counter()
        if left <= 0:
            return
        if left > 0.004:
            time.sleep(left - 0.003)


class Rig:
    def __init__(self, cam, grab):
        self.cam = cam
        self.grab = grab
        self.cv2 = grab.cv2

    def stop(self, axis: Axis) -> None:
        self.cam.set_rel(axis, 0)

    def stop_all(self) -> None:
        for ax in (Axis.PAN, Axis.TILT):
            try:
                self.cam.set_rel(ax, 0)
            except Exception:  # noqa: BLE001
                pass

    def motion(self, t0: float, t1: float) -> list[tuple[float, float, float]]:
        """(t, dx, dy) per frame between monotonic times t0..t1 (320x180 px)."""
        return shifts(self.cv2, self.grab.window(t0, t1))

    def settle(self, max_s: float = 4.0) -> None:
        wait_still(self.grab, max_s, 0.4)

    def zoom(self, z: int, wait: float = 8.5) -> None:
        self.cam.set_abs(Axis.ZOOM, z)
        time.sleep(wait)


def tap(rig: Rig, axis: Axis, sign: int, ms: float) -> tuple[float, float, float]:
    """One tap; returns (dx, dy, moving seconds) summed from the video."""
    rig.settle()
    t_mono = time.monotonic()
    t = time.perf_counter()
    rig.cam.set_rel(axis, sign)
    sleep_until(t + ms / 1000.0)
    rig.cam.set_rel(axis, 0)
    time.sleep(0.08)
    rig.cam.set_rel(axis, 0)
    time.sleep(1.3)
    sh = rig.motion(t_mono - 0.05, t_mono + 1.35)
    dx = sum(s[1] for s in sh)
    dy = sum(s[2] for s in sh)
    mv = [s[0] for s in sh if math.hypot(s[1], s[2]) > 0.15]
    dur = (mv[-1] - mv[0]) if len(mv) > 1 else 0.0
    return dx, dy, dur


def taps_test(rig: Rig) -> None:
    out("\n== Taps: start -> wait N ms -> stop (picture px on a 320 px wide frame) ==")
    durations = (0, 15, 30, 45, 60, 90, 130)
    for zoom in (100, 1000):
        rig.zoom(zoom, 9.0)
        out(f"-- zoom {zoom} --")
        out(f"{'axis':5} {'N ms':>5} {'px fwd':>7} {'px back':>8} {'% width':>8} {'moving s':>9}")
        for axis in (Axis.PAN, Axis.TILT):
            for ms in durations:
                f = tap(rig, axis, 1, ms)
                b = tap(rig, axis, -1, ms)
                fwd, back = (f[0], b[0]) if axis == Axis.PAN else (f[1], b[1])
                pct = 100.0 * (abs(fwd) + abs(back)) / 2 / W
                out(f"{axis.value:5} {ms:5.0f} {fwd:7.1f} {back:8.1f} {pct:7.2f}% {statistics.mean((f[2], b[2])):9.2f}")
    rig.zoom(100, 9.0)


def steps_test(rig: Rig) -> None:
    cam = rig.cam
    out("\n== Logitech step command (pan & tilt in one command), wide zoom ==")
    if getattr(cam, "_lxu_node", None) is None:
        out("  no Logitech peripheral XU - skipped")
        return
    out(f"{'step':10} {'dx':>7} {'dy':>7} {'both%':>6} {'moving s':>9}")
    singles = {}
    for dp, dt in ((1, 0), (-1, 0), (0, 1), (0, -1), (1, 1), (-1, -1)):
        rig.settle()
        t0 = time.monotonic()
        cam.xu_step(dp, dt)
        time.sleep(2.5)
        sh = rig.motion(t0 - 0.05, t0 + 2.5)
        dx = sum(s[1] for s in sh)
        dy = sum(s[2] for s in sh)
        mv = [s for s in sh if math.hypot(s[1], s[2]) > 0.15]
        both = 100.0 * sum(1 for s in mv if abs(s[1]) > 0.2 and abs(s[2]) > 0.2) / max(1, len(mv))
        dur = (mv[-1][0] - mv[0][0]) if len(mv) > 1 else 0.0
        singles[(dp, dt)] = (dx, dy, dur)
        out(f"({dp:+d},{dt:+d})    {dx:7.1f} {dy:7.1f} {both:5.0f}% {dur:9.2f}")
    out(f"  (selector 1 size used: {cam._lxu_len.get(1)})")
    # a stream of diagonal steps, only if one step is small enough to be useful
    dx, dy, dur = singles[(1, 1)]
    if abs(dx) < 25 and abs(dy) < 25 and dur > 0.05:
        for period in (max(0.08, dur * 0.8), max(0.1, dur)):
            res = []
            for sgn in (1, -1):
                rig.settle()
                t0 = time.monotonic()
                tp = time.perf_counter()
                n = 0
                while time.perf_counter() - tp < 2.0:
                    cam.xu_step(sgn, sgn)
                    n += 1
                    sleep_until(tp + n * period)
                time.sleep(max(1.0, dur + 0.5))
                sh = rig.motion(t0 - 0.05, time.monotonic())
                res.append(diag_metrics(sh, t0 + 0.3, t0 + 2.0))
            out("  step stream every %.0f ms: %s" % (period * 1000, fmt_diag(avg_diag(res))))
    else:
        out("  one diagonal step is large or instant - no step stream tested")


def diag_metrics(sh, t0: float, t1: float) -> dict:
    during = [(dx, dy) for t, dx, dy in sh if t0 <= t <= t1]
    n = max(1, len(during))
    dur = max(0.1, t1 - t0)
    moving = [(dx, dy) for dx, dy in during if math.hypot(dx, dy) >= 0.15]
    both = sum(1 for dx, dy in moving if abs(dx) > 0.2 and abs(dy) > 0.2)
    one = len(moving) - both
    # direction wobble: spread of per-frame motion angles (ladder = large spread)
    angs = [math.atan2(abs(dy), abs(dx)) for dx, dy in moving]
    spread = math.degrees(statistics.pstdev(angs)) if len(angs) > 2 else float("nan")
    return {"px": sum(abs(d[0]) for d in during) / dur, "py": sum(abs(d[1]) for d in during) / dur,
            "still": 100.0 * (n - len(moving)) / n, "both": 100.0 * both / n, "one": 100.0 * one / n,
            "spread": spread}


def avg_diag(rs: list[dict]) -> dict:
    return {k: statistics.mean(r[k] for r in rs) for k in rs[0]}


def fmt_diag(m: dict) -> str:
    return (f"pan {m['px']:5.1f} px/s  tilt {m['py']:5.1f} px/s  still {m['still']:3.0f}%  both {m['both']:3.0f}%"
            f"  one-axis {m['one']:3.0f}%  angle spread {m['spread']:4.1f} deg")


def diag_test(rig: Rig) -> None:
    cam = rig.cam
    out("\n== Fast time-shared diagonals (wide zoom, 2 s each way) ==")
    out("ladder = many one-axis frames and a big angle spread; smooth = mostly 'both' and a small spread")
    for cycle_ms in (40, 60, 80, 100, 140, 200, 300):
        res = []
        for sgn in (1, -1):
            rig.settle()
            t0 = time.monotonic()
            tp = time.perf_counter()
            half = cycle_ms / 2000.0
            k = 0
            while time.perf_counter() - tp < 2.0:
                cam.set_rel(Axis.PAN if k % 2 == 0 else Axis.TILT, sgn)
                k += 1
                sleep_until(tp + k * half)
            rig.stop_all()
            time.sleep(0.08)
            rig.stop_all()
            time.sleep(1.0)
            sh = rig.motion(t0 - 0.05, time.monotonic())
            res.append(diag_metrics(sh, t0 + 0.3, t0 + 2.0))
        out(f"cycle {cycle_ms:4d} ms: " + fmt_diag(avg_diag(res)))
    for name, axis in (("pan only", Axis.PAN), ("tilt only", Axis.TILT)):
        res = []
        for sgn in (1, -1):
            rig.settle()
            t0 = time.monotonic()
            cam.set_rel(axis, sgn)
            time.sleep(2.0)
            rig.stop_all()
            time.sleep(0.08)
            rig.stop_all()
            time.sleep(1.0)
            res.append(diag_metrics(rig.motion(t0 - 0.05, time.monotonic()), t0 + 0.3, t0 + 2.0))
        out(f"{name:15}: " + fmt_diag(avg_diag(res)))


def sweep_test(rig: Rig) -> None:
    cam = rig.cam
    out("\n== Pan sweep: is the pan speed the same across the whole range? (wide zoom) ==")
    cam.set_rel(Axis.PAN, -1)                       # to the left end stop
    time.sleep(18.0)
    rig.stop_all()
    time.sleep(1.0)
    for sgn, name in ((1, "left -> right"), (-1, "right -> left")):
        t0 = time.monotonic()
        cam.set_rel(Axis.PAN, sgn)
        time.sleep(18.0)
        rig.stop_all()
        time.sleep(0.08)
        rig.stop_all()
        time.sleep(1.0)
        sh = rig.motion(t0, t0 + 18.0)
        # 1-second bins of |dx| speed; position = cumulative |dx| as % of the whole sweep
        total = sum(abs(s[1]) for s in sh) or 1.0
        bins: dict[int, list] = {}
        cum = 0.0
        for t, dx, dy in sh:
            cum += abs(dx)
            bins.setdefault(int(t - t0), []).append((abs(dx), cum / total * 100.0))
        out(f"-- {name}: total {total:.0f} px --")
        rows = []
        for b in sorted(bins):
            v = bins[b]
            dt_frames = len(v)
            speed = sum(x for x, _ in v) / 1.0
            rows.append(f"{b:2d}s {speed:5.1f}px/s @{v[-1][1]:4.0f}%  ({dt_frames} fr)")
        for i in range(0, len(rows), 3):
            out("   " + "   ".join(rows[i:i + 3]))
    # back near the middle is not needed: slot 8 is recalled at the end


def _orb_dx(cv2, orb, bf, a, b):
    """Robust horizontal/vertical shift a->b (feature matching + RANSAC; immune to repeating
    patterns that can fool phase correlation). None if not enough texture."""
    import numpy as np
    k1, d1 = orb.detectAndCompute(a, None)
    k2, d2 = orb.detectAndCompute(b, None)
    if d1 is None or d2 is None or len(k1) < 15 or len(k2) < 15:
        return None
    m = bf.match(d1, d2)
    if len(m) < 12:
        return None
    src = np.float32([k1[x.queryIdx].pt for x in m])
    dst = np.float32([k2[x.trainIdx].pt for x in m])
    M, inl = cv2.estimateAffinePartial2D(src, dst, method=cv2.RANSAC, ransacReprojThreshold=2.0)
    if M is None or inl is None or int(inl.sum()) < 10:
        return None
    return float(M[0, 2]), float(M[1, 2])


def sweep2_test(rig: Rig) -> None:
    """Pan from the left end stop to the right one, speed by feature matching every frame."""
    cv2 = rig.cv2
    orb = cv2.ORB_create(800)
    bf = cv2.BFMatcher(cv2.NORM_HAMMING, crossCheck=True)
    cam = rig.cam
    out("\n== Pan sweep v2 (feature matching): speed along the whole pan range, wide zoom ==")
    cam.set_rel(Axis.PAN, -1)
    time.sleep(25.0)
    rig.stop_all()
    time.sleep(1.0)
    for sgn, name in ((1, "left -> right"), (-1, "right -> left")):
        t0 = time.monotonic()
        cam.set_rel(Axis.PAN, sgn)
        time.sleep(25.0)
        rig.stop_all()
        time.sleep(0.08)
        rig.stop_all()
        time.sleep(0.5)
        fr = rig.grab.window(t0, t0 + 25.0)
        fps = (len(fr) - 1) / max(0.1, fr[-1][0] - fr[0][0]) if len(fr) > 1 else 0.0
        pts = []          # (t, dx) per frame pair, 320 px scale
        fails = 0
        for (ta, a), (tb, b) in zip(fr, fr[1:]):
            a2, b2 = cv2.resize(a, (320, 180)), cv2.resize(b, (320, 180))
            s = _orb_dx(cv2, orb, bf, a2, b2)
            if s is None:
                fails += 1
                continue
            pts.append((tb - t0, s[0], tb - ta))
        moving = [t for t, dx, _ in pts if abs(dx) > 0.3]
        end_t = moving[-1] if moving else 0.0
        out(f"-- {name}: {fps:.1f} fps, {fails} unmatched frame pairs, picture moved until {end_t:.1f} s "
            f"(= reached the end stop) --")
        bins: dict = {}
        for t, dx, dt in pts:
            bins.setdefault(int(t), []).append((abs(dx), dt))
        total = sum(abs(dx) for _, dx, _ in pts) or 1.0
        cum = 0.0
        rows = []
        for b in sorted(bins):
            v = bins[b]
            px = sum(x for x, _ in v)
            span = sum(d for _, d in v) or 1.0
            cum += px
            rows.append(f"{b:2d}s {px / span:5.1f}px/s @{cum / total * 100:4.0f}%")
        for i in range(0, len(rows), 4):
            out("   " + "   ".join(rows[i:i + 4]))
        out(f"   total {total:.0f} px (320 px = one picture width)")


def ramp_test(rig: Rig) -> None:
    """The PTZ Pro 2 speeds up ~2.2x after ~2 s of holding. Can re-sending the command (or a
    harmless command on the other axis) keep it at the calm starting speed?"""
    cv2 = rig.cv2
    orb = cv2.ORB_create(800)
    bf = cv2.BFMatcher(cv2.NORM_HAMMING, crossCheck=True)
    cam = rig.cam
    out("\n== Hold speed-up: can the app keep pan at the starting speed? (wide zoom, 6 s holds) ==")
    variants = [("plain hold", None, 0.0), ("re-send pan every 1.0 s", "same", 1.0),
                ("re-send pan every 0.5 s", "same", 0.5), ("tilt 0 every 1.0 s", "tilt0", 1.0),
                ("stop+start every 1.5 s", "restart", 1.5)]
    sgn = 1
    cam.set_rel(Axis.PAN, -1)
    time.sleep(11.0)                                   # left end stop ...
    rig.stop_all()
    time.sleep(0.5)
    cam.set_rel(Axis.PAN, 1)                           # ... then to about the middle (sweep2: 9.2 s
    time.sleep(4.6)                                    # end to end), so 4 s holds never hit an end
    rig.stop_all()
    for name, kind, every in variants:
        time.sleep(0.8)
        t0 = time.monotonic()
        tp = time.perf_counter()
        cam.set_rel(Axis.PAN, sgn)
        n = 1
        while time.perf_counter() - tp < 4.2:
            if kind:
                sleep_until(tp + n * every)
                if time.perf_counter() - tp >= 4.2:
                    break
                if kind == "same":
                    cam.set_rel(Axis.PAN, sgn)
                elif kind == "tilt0":
                    cam.set_rel(Axis.TILT, 0)
                elif kind == "restart":
                    cam.set_rel(Axis.PAN, 0)
                    cam.set_rel(Axis.PAN, sgn)
                n += 1
            else:
                time.sleep(0.05)
        rig.stop_all()
        time.sleep(0.08)
        rig.stop_all()
        time.sleep(0.6)
        fr = rig.grab.window(t0, t0 + 4.4)
        bins: dict = {}
        for (ta, a), (tb, b) in zip(fr, fr[1:]):
            s = _orb_dx(cv2, orb, bf, cv2.resize(a, (320, 180)), cv2.resize(b, (320, 180)))
            if s is not None:
                bins.setdefault(int((tb - t0) * 2), []).append((abs(s[0]), tb - ta))
        row = []
        for b in range(9):
            v = bins.get(b, [])
            span = sum(d for _, d in v) or 1.0
            row.append(f"{sum(x for x, _ in v) / span:5.1f}")
        out(f"{name:26} px/s per 0.5 s: " + " ".join(row))
        sgn = -sgn                                     # come back the other way next time
    out("(steady numbers = no speed-up; the plain hold shows the camera's own speed-up)")


def zoom_stop_test(rig: Rig) -> None:
    """Below ~475 a moving lens ignores new targets, so holding + / - zooms there in hops. The IR
    remote does stop a zoom there - can we? Start 100 -> 400, try to interrupt after 1.2 s, watch
    where the picture really goes. Also: how long is the pause between two QUEUED hops?"""
    from ptzcontrol.camera import uvc_windows as U
    cam, grab = rig.cam, rig.grab
    sc = Scaler(rig.cv2)
    cc_zoom_relative = 13

    def rel_zoom(value: int) -> None:
        errs = []
        for style in cam._t.rel_styles:
            for flags in cam.REL_FLAG_CANDIDATES:
                try:
                    cam.send_relative(cc_zoom_relative, value, style, flags)
                    return
                except Exception as e:  # noqa: BLE001
                    errs.append(f"{style}/0x{flags:x}:{U._hr(e)}")
        raise RuntimeError("rejected " + " ".join(errs))

    def save_recall() -> None:
        cam.hw_preset_save(7)
        cam.hw_preset_recall(7)

    def track(t0: float, t1: float) -> list:
        pts = []
        for t, g in grab.window(t0, t1)[::2]:
            s = sc.scale(g)
            if s is not None:
                pts.append((t - t0, 100.0 * s))        # zoom units ~ 100 x magnification
        return pts

    def at(pts, t: float) -> float:
        return min(pts, key=lambda p: abs(p[0] - t))[1] if pts else float("nan")

    out("\n== Can a moving lens be stopped in the wide zoom zone? (100 -> 400, interrupt at 1.2 s) ==")
    out(f"{'interrupt':26} {'@1.2s':>6} {'@1.7s':>6} {'@3.0s':>6} {'@6.5s':>6}   (a stop = the last three equal @1.2s)")
    cases = [("none", None), ("target 130", lambda: cam.set_abs(Axis.ZOOM, 130)),
             ("pan STOP + target", lambda: (cam.set_rel(Axis.PAN, 0), cam.set_abs(Axis.ZOOM, 130))),
             ("zoom relative 0", lambda: rel_zoom(0)),
             ("autofocus on + target", lambda: (cam.set_auto(Axis.FOCUS, True), cam.set_abs(Axis.ZOOM, 130))),
             ("save + recall preset 7", save_recall)]
    for name, act in cases:
        rig.zoom(100, 8.5)
        wait_still(grab, 5.0)
        if not sc.set_ref(grab.frames[-1][1]):
            out("  scene too plain - point the camera at something with detail")
            return
        t0 = time.monotonic()
        cam.set_abs(Axis.ZOOM, 400)
        sleep_until(time.perf_counter() + 1.2)
        err = ""
        try:
            if act:
                act()
        except Exception as e:  # noqa: BLE001
            err = f"  ERROR {e}"[:150]
        time.sleep(5.4)
        pts = track(t0, t0 + 6.6)
        out(f"{name:26} " + " ".join(f"{at(pts, t):6.0f}" for t in (1.2, 1.7, 3.0, 6.5)) + err)

    rig.zoom(100, 8.5)
    wait_still(grab, 5.0)
    sc.set_ref(grab.frames[-1][1])
    try:
        t0 = time.monotonic()
        rel_zoom(1)                                     # native continuous zoom, if the camera has it
        time.sleep(1.0)
        rel_zoom(0)
        time.sleep(1.5)
        pts = track(t0, t0 + 2.5)
        out(f"zoom relative +1 for 1 s: 100 -> {at(pts, 1.0):.0f} @1.0s -> {at(pts, 2.5):.0f} @2.5s")
    except Exception as e:  # noqa: BLE001
        out(f"zoom relative +1: {e}"[:220])

    out("\n-- pause between hops 100 -> 130 -> 200 --")
    for name, queue_at in (("next hop queued at 0.5 s", 0.5), ("next hop sent after the stop", None)):
        rig.zoom(100, 8.5)
        wait_still(grab, 5.0)
        sc.set_ref(grab.frames[-1][1])
        t0 = time.monotonic()
        p0 = time.perf_counter()
        cam.set_abs(Axis.ZOOM, 130)
        sleep_until(p0 + (queue_at or 1.75))            # 100 -> 130 takes about 1.3-1.5 s
        cam.set_abs(Axis.ZOOM, 200)
        time.sleep(5.0)
        pts = track(t0, t0 + 5.0)
        inner = [t for t, z in pts if 127 <= z <= 134]  # time the picture rests around 130
        out(f"{name:30} rests at 130 for {max(inner) - min(inner) if inner else 0.0:.2f} s, "
            f"reaches 195 at {next((t for t, z in pts if z >= 195), float('nan')):.2f} s")


def follow_test(rig: Rig) -> None:
    """The numbers Auto Track needs (tracking/framing.py, tools/track_sim.py): delay from a command to
    the picture, pan/tilt speed at several zooms, and which pauses restart the slow first phase."""
    cv2, cam, grab = rig.cv2, rig.cam, rig.grab
    orb, bf = cv2.ORB_create(800), cv2.BFMatcher(cv2.NORM_HAMMING, crossCheck=True)

    def track(t0: float, t1: float, i: int) -> list:
        fr, pts = grab.window(t0 - 0.1, t1), []
        for (ta, a), (tb, b) in zip(fr, fr[1:]):
            s = _orb_dx(cv2, orb, bf, cv2.resize(a, (320, 180)), cv2.resize(b, (320, 180)))
            pts.append((tb - t0, None if s is None else abs(s[i]), tb - ta))
        return pts

    def speed(pts: list, a: float, b: float) -> float:      # picture widths (heights) per second
        v = [(d, dt) for t, d, dt in pts if a <= t < b and d is not None]
        return sum(d for d, _ in v) / (sum(dt for _, dt in v) or 1.0)

    out("\n== Following: delay, speed by zoom, slow phase after a pause ==")
    for zoom in (100, 250, 450):
        rig.zoom(zoom, 8.0)
        for axis, secs, size, i in ((Axis.PAN, 3.2, 320.0, 0), (Axis.TILT, 0.9, 180.0, 1)):
            if axis == Axis.PAN and zoom == 450:
                secs = 2.6
            row = []
            for sgn in (1, -1):
                rig.settle()
                t0 = time.monotonic()
                cam.set_rel(axis, sgn)
                time.sleep(secs)
                t1 = time.monotonic()
                rig.stop_all()
                time.sleep(0.08)
                rig.stop_all()
                time.sleep(0.9)
                pts = track(t0, t1 + 0.9, i)
                start = next((t for t, d, _ in pts if t > 0 and d is not None and d > 0.4), float("nan"))
                stop = max([t for t, d, _ in pts if d is not None and d > 0.4] or [float("nan")]) - (t1 - t0)
                half = [f"{speed(pts, k / 2, k / 2 + 0.5) / size:.2f}" for k in range(int(secs * 2))]
                row.append(f"{sgn:+d}: starts {start:.2f} s, stops {stop:.2f} s after; per 0.5 s: {' '.join(half)}")
            out(f"zoom {zoom:4} {axis.value:5} " + "   ".join(row))
    rig.zoom(100, 8.0)
    for pause in (0.0, 0.1, 0.25, 0.5, 1.0):                  # 2.6 s run, pause, 1.2 s run the same way
        for sgn in (1, -1):
            rig.settle()
            cam.set_rel(Axis.PAN, sgn)
            time.sleep(2.6)
            if pause:
                cam.set_rel(Axis.PAN, 0)
                time.sleep(pause)
                cam.set_rel(Axis.PAN, sgn)
            t0 = time.monotonic()
            time.sleep(1.2)
            rig.stop_all()
            time.sleep(0.08)
            rig.stop_all()
            time.sleep(0.5)
            if sgn > 0:
                pts = track(t0, t0 + 1.2, 0)
                out(f"pause {pause:.2f} s, then (per 0.2 s): "
                    + " ".join(f"{speed(pts, k / 5, k / 5 + 0.2) / 320:.2f}" for k in range(1, 6)))


def zoom_chain_test(rig: Rig) -> None:
    """Is a chain of SHORT hops, each queued while the one before is still running, as smooth as
    one long glide? And what exactly does a preset recall do to a moving lens?"""
    from ptzcontrol.camera import uvc_windows as U
    from ptzcontrol.motion.zoom_model import ZoomCurve
    cam, grab = rig.cam, rig.grab
    q = U.MODEL_QUIRKS[("046d", "085f")]["motion"]
    c_in, c_out = ZoomCurve.from_knots(q["zoom_in_knots"]), ZoomCurve.from_knots(q["zoom_out_knots"])

    def after(pos: float, d: int, secs: float) -> float:
        if d > 0:
            return c_in.pos_at(c_in.time_at(pos) + secs)
        return 1100 - c_out.pos_at(c_out.time_at(1100 - pos) + secs)

    def trace(t0: float, t1: float, z0: float) -> list:
        return [(t - t0, z0 * math.exp(ls)) for t, ls in chain_log_scale(Scaler(rig.cv2), grab.window(t0, t1))]

    def show(name: str, pts: list, secs: float) -> None:
        zs = []
        for k in range(int(secs * 4) + 1):
            near = min(pts, key=lambda p: abs(p[0] - k / 4)) if pts else (0, float("nan"))
            zs.append(near[1])
        out(f"{name:24} " + " ".join(f"{z:4.0f}" for z in zs))
        mv = [(b[0], (math.log(b[1] / a[1])) / max(1e-3, b[0] - a[0])) for a, b in zip(pts, pts[3:])]
        run = [r for t, r in mv if 0.6 < t < secs - 0.3]
        out(f"{'':24} frames standing still {100 * sum(1 for r in run if abs(r) < 0.06) / max(1, len(run)):.0f} %, "
            f"slowest 10 % {sorted(abs(r) for r in run)[len(run) // 10] if run else 0:.2f} /s, "
            f"median {statistics.median(abs(r) for r in run) if run else 0:.2f} /s")

    out("\n== Chained short zoom hops (zoom every 0.25 s) ==")
    for d, z0, end in ((1, 100, 460), (-1, 460, 110)):
        for name, hop, lead in (("one glide", None, 0), ("hops 0.6, queued 0.3 early", 0.6, 0.3),
                                ("hops 0.4, queued 0.2 early", 0.4, 0.2), ("hops 0.3, queued 0.2 early", 0.3, 0.2),
                                ("hops 0.6, queued 0.5 early", 0.6, 0.5)):
            rig.zoom(z0, 8.0)
            wait_still(grab, 5.0)
            t0, p0 = time.monotonic(), time.perf_counter()
            if hop is None:
                cam.set_abs(Axis.ZOOM, end)
            else:
                pos, t_end = float(z0), 0.25           # first hop: start delay ~0.25 s
                cam.set_abs(Axis.ZOOM, round(after(pos, d, hop)))
                while (end - pos) * d > 1:
                    pos = round(after(pos, d, hop))    # where the running hop ends, and when
                    t_end += hop
                    if (end - pos) * d <= 1 or t_end > 9:
                        break
                    sleep_until(p0 + t_end - lead)
                    cam.set_abs(Axis.ZOOM, round(max(min(after(pos, d, hop), 1000), 100)))
            sleep_until(p0 + 6.5)
            show(f"{'in ' if d > 0 else 'out'} {name}"[:24], trace(t0, t0 + 6.5, z0), 6.5)

    out("\n== Preset recall while the lens moves in the zone (100 -> 400, act at 1.2 s; zoom every 0.25 s) ==")

    def stop_by_preset(z: int):
        def act():
            cam.set_abs(Axis.ZOOM, z)
            cam.hw_preset_save(7)
            cam.hw_preset_recall(7)
        return act
    for name, act in (("no action", None), ("recall only (slot = 400)", lambda: cam.hw_preset_recall(7)),
                      ("target 130, save, recall", stop_by_preset(130))):
        rig.zoom(100, 8.0)
        wait_still(grab, 5.0)
        if name.startswith("recall only"):              # slot 7 = this pan/tilt, zoom target 400
            cam.set_abs(Axis.ZOOM, 400)
            time.sleep(6.0)
            cam.hw_preset_save(7)
            rig.zoom(100, 8.0)
            wait_still(grab, 5.0)
        t0, p0 = time.monotonic(), time.perf_counter()
        cam.set_abs(Axis.ZOOM, 400)
        sleep_until(p0 + 1.2)
        if act:
            act()
        took = time.perf_counter() - p0 - 1.2
        sleep_until(p0 + 7.0)
        show(name, trace(t0, t0 + 7.0, 100), 7.0)
        if act:
            out(f"{'':24} commands took {took * 1000:.0f} ms")


def zoom_taps_test(rig: Rig) -> None:
    cam = rig.cam
    sc = Scaler(rig.cv2)
    out("\n== Small zoom targets (does a small step move a little and stop exactly?) ==")
    out(f"{'from':>5} {'to':>5} {'want x':>7} {'got x':>7} {'max x':>7} {'settled s':>10}")
    for start, steps in ((100, (4, 8)), (300, (15, 30)), (600, (30, 60))):
        for st in steps:
            for direction in (1, -1):
                a = start if direction > 0 else start + st
                b = start + st if direction > 0 else start
                cam.set_abs(Axis.ZOOM, a)
                time.sleep(6.0)
                wait_still(rig.grab, 6.0)
                ref = rig.grab.frames[-1]
                if not sc.set_ref(ref[1]):
                    out(f"{a:5} {b:5}  scene too plain")
                    continue
                t0 = time.monotonic()
                cam.set_abs(Axis.ZOOM, b)
                time.sleep(3.5)
                series = []
                for t, g in rig.grab.window(t0, t0 + 3.5)[::2]:
                    s = sc.scale(g)
                    if s is not None:
                        series.append((t - t0, s))
                if not series:
                    out(f"{a:5} {b:5}  no matches")
                    continue
                want = b / a
                got = statistics.median(s for t, s in series if t > 2.5) if any(t > 2.5 for t, _ in series) \
                    else series[-1][1]
                ext = max(s for _, s in series) if direction > 0 else min(s for _, s in series)
                moving = [t for (t, s), (t2, s2) in zip(series, series[1:]) if abs(math.log(s2 / s)) > 0.004]
                settled = moving[-1] if moving else 0.0
                out(f"{a:5} {b:5} {want:7.3f} {got:7.3f} {ext:7.3f} {settled:10.2f}")


def main() -> int:
    ap = argparse.ArgumentParser()
    for flag in ("taps", "steps", "diag", "sweep", "zoomtaps", "sweep2", "ramp", "zoomstop", "zoomchain", "follow"):
        ap.add_argument(f"--{flag}", action="store_true")
    args = ap.parse_args()
    if not any(vars(args).values()):
        for k in vars(args):
            setattr(args, k, k != "sweep")       # sweep2 replaces the phase-correlation sweep
    if sys.platform != "win32":
        out("Needs Windows + the camera.")
        return 1
    from ptzcontrol.camera import registry
    from ptzcontrol.camera import uvc_windows as U

    registry.thread_init()
    cam = registry.create_camera("uvc", "")
    cam.open()
    grab = None
    saved = False
    try:
        out(f"feel_test  {time.strftime('%Y-%m-%d %H:%M:%S')}  {cam.info.name}  via {cam.transport}")
        idx = next(i for i, d in enumerate(U.list_devices()) if d.id == cam.info.id)
        grab = Grabber(idx)
        grab.start()
        time.sleep(1.5)
        if not grab.frames:
            out("no video frames (is another app using the camera?)")
            return 3
        rig = Rig(cam, grab)
        if cam.caps.hw_presets:
            cam.hw_preset_save(8)
            saved = True
            out("current view saved in camera slot 8 (recalled at the end)")
        rig.zoom(100, 9.0)
        if args.taps:
            taps_test(rig)
        if args.steps:
            steps_test(rig)
        if args.diag:
            diag_test(rig)
        if args.zoomtaps:
            zoom_taps_test(rig)
        if args.sweep:
            sweep_test(rig)
        if args.sweep2:
            sweep2_test(rig)
        if args.ramp:
            ramp_test(rig)
        if args.zoomstop:
            zoom_stop_test(rig)
        if args.follow:
            follow_test(rig)
        if args.zoomchain:
            zoom_chain_test(rig)
        return 0
    except Exception as e:  # noqa: BLE001
        out(f"ERROR: {e!r}\n{traceback.format_exc()}")
        return 9
    finally:
        try:
            for ax in (Axis.PAN, Axis.TILT):
                cam.set_rel(ax, 0)
            if saved:
                time.sleep(0.3)
                cam.hw_preset_recall(8)
                time.sleep(6.0)
                out("view restored from camera slot 8")
        except Exception as e:  # noqa: BLE001
            out(f"restore failed: {e}")
        if grab is not None:
            grab.close()
        cam.close()
        (log_dir() / "feeltest-latest.txt").write_text("\n".join(LINES) + "\n", encoding="utf-8")


if __name__ == "__main__":
    sys.exit(main())
