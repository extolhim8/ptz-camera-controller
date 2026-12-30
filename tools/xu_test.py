"""Hardware test: Logitech camera presets + step moves (vendor extension unit), video-verified.

    python tools/xu_test.py

1. Finds the Logitech peripheral extension unit (topology node) and reads its control sizes.
2. Preset round trip in camera slot 8 (slots 1-3 belong to the IR remote and are not touched):
   frame a view, save it, move away, recall it, and measure how close the picture comes back
   (pixel shift + zoom scale) and whether the zoom value read back follows the recall.
3. Step moves: one command moving pan, tilt, and pan+tilt together (diagonal).
The camera ends near where it started. Needs the camera video free (close OBS/Zoom/Camera).
Writes data/logs/xutest-latest.txt.
"""
from __future__ import annotations

import sys
import time
import traceback
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "tools"))

from motion_test import Grabber, Scaler, wait_still  # noqa: E402
from ptzcontrol.camera.base import Axis  # noqa: E402
from ptzcontrol.paths import log_dir  # noqa: E402

LINES: list[str] = []


def out(s: str = "") -> None:
    print(s, flush=True)
    LINES.append(str(s))


def shift(cv2, a, b):
    import numpy as np
    fa = cv2.resize(a, (320, 180)).astype(np.float32)
    fb = cv2.resize(b, (320, 180)).astype(np.float32)
    win = cv2.createHanningWindow((320, 180), cv2.CV_32F)
    (dx, dy), r = cv2.phaseCorrelate(fa, fb, win)
    return round(dx, 1), round(dy, 1), round(r, 2)


def rel(cam, axis, v, secs):
    cam.set_rel(Axis.TILT if axis == Axis.PAN else Axis.PAN, 0)
    cam.set_rel(axis, v)
    time.sleep(secs)
    cam.set_rel(axis, 0)
    time.sleep(0.1)
    cam.set_rel(axis, 0)


def main() -> int:
    if sys.platform != "win32":
        out("Needs Windows + the camera.")
        return 1
    from ptzcontrol.camera import registry
    from ptzcontrol.camera import uvc_windows as U

    registry.thread_init()
    cam = registry.create_camera("uvc", "")
    cam.open()
    grab = None
    try:
        out(f"xu_test  {time.strftime('%Y-%m-%d %H:%M:%S')}  {cam.info.name} {cam.info.vid}:{cam.info.pid}")
        out(f"transport: {cam.transport}   caps: {cam.caps.summary()}")
        t = cam._xu_t or cam._t
        topo = t.topology()
        names = {bytes(U.KSNODETYPE_DEV_SPECIFIC): "XU", bytes(U.KSNODETYPE_VIDEO_CAMERA_TERMINAL): "camera"}
        out("topology: " + ", ".join(f"{i}:{names.get(g, g.hex()[:8])}" for i, g in enumerate(topo)))
        out(f"Logitech peripheral XU node: {cam._lxu_node} (via {t.name})")
        if cam._lxu_node is None:
            for i in range(len(topo) or 16):
                out(f"  node {i}: supports peripheral XU = {t.xu_supported(U.XU_LOGITECH_PERIPHERAL, i)}")
            return 2
        for sel in (1, 2, 3):
            try:
                d = t.xu_get(U.XU_LOGITECH_PERIPHERAL, cam._lxu_node, sel)
                out(f"  selector {sel}: GET {len(d)} bytes {d.hex()}")
            except Exception as e:  # noqa: BLE001
                out(f"  selector {sel}: GET failed {e}")

        idx = next(i for i, d in enumerate(U.list_devices()) if d.id == cam.info.id)
        grab = Grabber(idx)
        grab.start()
        time.sleep(1.5)
        cv2 = grab.cv2
        sc = Scaler(cv2)

        def frame():
            wait_still(grab, 12.0)
            return grab.frames[-1][1]

        for trial, (zoom, pan_s, tilt_s) in enumerate(((350, 1.5, 0.6), (100, 2.0, 0.8)), 1):
            out(f"\n== Preset round trip {trial} (camera slot 8, zoom {zoom}) ==")
            cam.set_abs(Axis.ZOOM, zoom)
            time.sleep(8.5)
            a = frame()
            time.sleep(1.0)
            out(f"view A; zoom reads {cam.get_abs(Axis.ZOOM)}; A vs A+1s {shift(cv2, a, grab.frames[-1][1])}")
            cam.hw_preset_save(8)
            time.sleep(1.0)
            rel(cam, Axis.PAN, -1, pan_s)
            rel(cam, Axis.TILT, -1, tilt_s)
            cam.set_abs(Axis.ZOOM, 100 if zoom > 100 else 250)
            time.sleep(7.0)
            b = frame()
            out(f"moved away; shift A->B {shift(cv2, a, b)}")
            t0 = time.monotonic()
            cam.hw_preset_recall(8)
            series = []
            while time.monotonic() - t0 < 12.0:
                time.sleep(0.5)
                series.append((round(time.monotonic() - t0, 1), shift(cv2, a, grab.frames[-1][1])[:2]))
            c = frame()
            sc.set_ref(a)
            s_ = sc.scale(c)
            out(f"after recall (s: dx,dy): {series[::2]}")
            out(f"  final A vs recalled: shift {shift(cv2, a, c)}, scale {s_ if s_ is None else round(s_, 3)}, "
                f"zoom reads {cam.get_abs(Axis.ZOOM)}")
        out("  (shift ~0 and scale ~1.0 = the preset restored pan, tilt and zoom)")

        steps = ((1, 0), (-1, 0), (0, 1), (0, -1), (1, 1), (-1, -1)) if "--steps" in sys.argv else ()
        if steps:
            out("\n== Step moves (one command each, 5 repeats, at wide zoom) ==")
            cam.set_abs(Axis.ZOOM, 100)
            time.sleep(8.0)
        for dp, dt in steps:
            f0 = frame()
            try:
                for _ in range(5):
                    cam.xu_step(dp, dt)
                    time.sleep(0.15)
            except Exception as e:  # noqa: BLE001
                out(f"  step ({dp:+d},{dt:+d}): failed {e}")
                continue
            f1 = frame()
            out(f"  step ({dp:+d},{dt:+d}) x5: picture shift {shift(cv2, f0, f1)} "
                f"(selector 1 size used: {cam._lxu_len.get(U.LXU_PANTILT_RELATIVE)})")

        out("\nback to wide zoom")
        cam.set_abs(Axis.ZOOM, 100)
        return 0
    except Exception as e:  # noqa: BLE001
        out(f"ERROR: {e!r}\n{traceback.format_exc()}")
        return 9
    finally:
        try:
            for ax in (Axis.PAN, Axis.TILT):
                cam.set_rel(ax, 0)
        except Exception:  # noqa: BLE001
            pass
        if grab is not None:
            grab.close()
        cam.close()
        (log_dir() / "xutest-latest.txt").write_text("\n".join(LINES) + "\n", encoding="utf-8")


if __name__ == "__main__":
    sys.exit(main())
