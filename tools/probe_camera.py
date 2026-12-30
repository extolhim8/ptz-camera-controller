"""Hardware probe for UVC PTZ cameras on Windows.

    python tools/probe_camera.py            # read-only: devices, open strategies, ranges, values
    python tools/probe_camera.py --move     # ALSO short movement tests (camera moves, then
                                            # returns to where it started)

Writes a human-readable report + JSON to data/logs/probe-<timestamp>.{txt,json} and
data/logs/probe-latest.json. Never opens the video stream (OBS/Zoom can keep running).
"""
from __future__ import annotations

import argparse
import json
import platform
import subprocess
import sys
import time
import traceback
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from ptzcontrol import __version__  # noqa: E402
from ptzcontrol.paths import log_dir  # noqa: E402

REPORT: dict = {"tool": "probe_camera", "app_version": __version__, "time": datetime.now().isoformat(),
                "python": sys.version, "platform": platform.platform()}
LINES: list[str] = []


def out(msg: str = "") -> None:
    print(msg, flush=True)
    LINES.append(msg)


def err_str(e: Exception) -> str:
    code = getattr(e, "hresult", None)
    if isinstance(code, int):
        return f"hr=0x{code & 0xFFFFFFFF:08X}"
    win = getattr(e, "winerror", None)
    if isinstance(win, int):
        return f"winerror={win}"
    return f"{type(e).__name__}: {e}"


def running_apps() -> list[str]:
    try:
        res = subprocess.run(["tasklist", "/fo", "csv", "/nh"], capture_output=True, text=True, timeout=10)
        names = {line.split(",")[0].strip('"').lower() for line in res.stdout.splitlines() if line}
    except Exception:  # noqa: BLE001
        return []
    interesting = ("obs64.exe", "obs32.exe", "zoom.exe", "teams.exe", "ms-teams.exe", "logioptionsplus.exe",
                   "logitune.exe", "camo.exe", "windowscamera.exe", "propresenter.exe", "easyworship.exe")
    return sorted(n for n in names if n in interesting)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--move", action="store_true", help="run movement tests (camera moves briefly)")
    ap.add_argument("--calib", action="store_true",
                    help="node-level controls, diagonal via PANTILT_RELATIVE, fine zoom timing curve (~4 min)")
    ap.add_argument("--speed", action="store_true",
                    help="measure pan/tilt speed at several zoom levels + diagonals (needs the camera video free)")
    ap.add_argument("--device", default="", help="device name substring (default: first PTZ camera)")
    args = ap.parse_args()
    if sys.platform != "win32":
        out("This probe needs Windows.")
        return 1

    import comtypes

    from ptzcontrol.camera import uvc_windows as U
    from ptzcontrol.camera.registry import pick_camera

    REPORT["comtypes"] = getattr(comtypes, "__version__", "?")
    REPORT["running_apps"] = running_apps()
    out(f"PTZ Controller probe v{__version__}  {REPORT['platform']}  python {sys.version.split()[0]}")
    out(f"Camera-related apps running: {', '.join(REPORT['running_apps']) or 'none'}")
    out("=" * 78)

    devices = U.list_devices()
    REPORT["devices"] = [d.__dict__ for d in devices]
    out(f"Video devices ({len(devices)}):")
    for i, d in enumerate(devices):
        out(f"  [{i}] {d.name!r}  vid={d.vid or '-'} pid={d.pid or '-'}  model={d.model or '-'}")
    info = pick_camera(devices, args.device)
    if info is None:
        out("\nNo PTZ camera found. Is it plugged in? Try --device \"<name>\".")
        return 2
    out(f"\nProbing: {info.name} ({info.model or 'unknown model'})\n  {info.id}")
    try:
        _m, bag = U._find_moniker(info)
        REPORT["moniker"] = {k: U._read_prop(bag, k) for k in ("FriendlyName", "CLSID", "Description", "DevicePath")}
        out(f"  moniker CLSID: {REPORT['moniker']['CLSID'] or '-'}")
    except Exception as e:  # noqa: BLE001
        REPORT["moniker_error"] = err_str(e)

    # ---- try every way of opening the controls, on this (STA) thread and on an MTA worker
    import threading

    strat = try_strategies(U, info, "main thread (STA)")
    mta: dict = {}

    def worker():
        U.thread_init()
        mta.update(try_strategies(U, info, "worker thread (MTA, like the app)"))
    th = threading.Thread(target=worker)
    th.start()
    th.join(60)
    REPORT["strategies"] = strat
    REPORT["strategies_mta"] = mta
    working = [n for n, e in strat.items() if e.get("ok")]
    if not working:
        out("\nNo way to reach the camera controls worked. Please send data/logs/probe-latest.json.")
        return 3
    out(f"\nUsing: {working[0]}")
    cam = U.UvcCamera(info, strategies=[working[0]])
    cam.open()
    t = cam.raw()
    REPORT["transport"] = t.name
    return probe_details(cam, t, U, args)


def try_strategies(U, info, label: str) -> dict:
    out(f"\nOpen strategies - {label}:")
    strat: dict = {}
    for name in U.STRATEGIES:
        cam = U.UvcCamera(info, strategies=[name])
        entry: dict = {}
        try:
            cam.open()
            t = cam.raw()
            entry["ok"] = True
            entry["rel_styles"] = list(t.rel_styles)
            for key, fn in (("pan_range", lambda: t.cc_range(U.CC_PAN)),
                            ("pan_rel_range", lambda: t.cc_range(U.CC_PAN_RELATIVE)),
                            ("zoom_range", lambda: t.cc_range(U.CC_ZOOM)),
                            ("zoom_get", lambda: t.cc_get(U.CC_ZOOM))):
                try:
                    entry[key] = fn()
                except Exception as e:  # noqa: BLE001
                    entry[key] = f"ERR {err_str(e)}"
            if name == "ks-file":
                entry["zoom_basic_raw"] = ks_raw(t, U, U.CC_ZOOM)
        except Exception as e:  # noqa: BLE001
            entry["ok"] = False
            entry["error"] = cam.open_report[-1][1] if cam.open_report else err_str(e)
        finally:
            try:
                cam.close()
            except Exception:  # noqa: BLE001
                pass
        strat[name] = entry
        out(f"  {name:13s} " + ("OK   " + " ".join(f"{k}={v}" for k, v in entry.items() if k != "ok")
                                if entry["ok"] else f"FAIL {entry['error']}"))
    return strat


def ks_raw(t, U, prop) -> str:
    """Hex dump of a BASICSUPPORT answer (to debug the KS-file transport)."""
    from ctypes import c_ubyte
    req = t._req(U.PROPSETID_VIDCAP_CAMERACONTROL, prop, U.KSPROPERTY_TYPE_BASICSUPPORT)
    buf = (c_ubyte * 512)()
    try:
        n = t._ks(req, buf)
    except Exception as e:  # noqa: BLE001
        return f"ERR {err_str(e)}"
    return f"n={n} " + bytes(buf)[: max(int(n), 0)][:96].hex()


class VideoMotion:
    """Measures how far the picture moved (pixels) by phase correlation - used to verify
    pan/tilt moves on cameras that don't report their position. Needs the camera's video,
    so it only works when no other app (OBS/Zoom) is using it; otherwise it is skipped."""

    def __init__(self, index: int):
        import cv2
        self.cv2 = cv2
        self.cap = cv2.VideoCapture(index, cv2.CAP_DSHOW)
        if not self.cap.isOpened():
            raise RuntimeError("camera video busy or unavailable")
        self.cap.set(cv2.CAP_PROP_FRAME_WIDTH, 640)
        self.cap.set(cv2.CAP_PROP_FRAME_HEIGHT, 360)
        if self.frame() is None:
            raise RuntimeError("no frames")

    def frame(self, reads: int = 4):
        img = None
        for _ in range(reads):                  # drop buffered frames
            ok, f = self.cap.read()
            if ok:
                img = f
        if img is None:
            return None
        g = self.cv2.cvtColor(self.cv2.resize(img, (320, 180)), self.cv2.COLOR_BGR2GRAY)
        return g.astype("float32")

    def shift(self, a, b):
        (dx, dy), resp = self.cv2.phaseCorrelate(a, b)
        return round(float(dx), 1), round(float(dy), 1), round(float(resp), 2)

    def close(self):
        self.cap.release()


def probe_details(cam, t, U, args) -> int:
    # ---- ranges for every camera-control id
    out("\nCamera control  (id name: range=min,max,step,default,caps | get=value,flags)")
    ranges = {}
    for pid in range(20):
        name = U.CC_NAMES[pid]
        entry = {"id": pid}
        try:
            r = t.cc_range(pid)
            if r is not None:
                entry["range"] = list(r)
        except Exception as e:  # noqa: BLE001
            entry["range_error"] = err_str(e)
        try:
            entry["get"] = list(t.cc_get(pid))
        except Exception as e:  # noqa: BLE001
            entry["get_error"] = err_str(e)
        ranges[name] = entry
        out(f"  {pid:2d} {name:24s} " + "  ".join(f"{k}={v}" for k, v in entry.items() if k != "id"))
    REPORT["camera_control"] = ranges

    vpa_r = {}
    out("\nVideo proc amp:")
    for name, pid in U.VPA_NAMES.items():
        try:
            r = t.vpa_range(pid)
            v = t.vpa_get(pid) if r else None
            vpa_r[name] = {"range": None if r is None else list(r), "get": None if v is None else list(v)}
            if r:
                out(f"  {name:24s} range={list(r)} value={list(v)}")
        except Exception as e:  # noqa: BLE001
            vpa_r[name] = {"error": err_str(e)}
    REPORT["video_proc_amp"] = vpa_r
    REPORT["caps_summary"] = cam.caps.summary()
    REPORT["combined_pantilt"] = cam.caps.combined_pantilt
    REPORT["readable"] = sorted(a.value for a in cam.caps.readable)
    out(f"\nCapabilities: {cam.caps.summary()}")
    out(f"Combined PANTILT_RELATIVE: {cam.caps.combined_pantilt}   readable: {REPORT['readable']}")

    if args.calib:
        try:
            idx = next(i for i, d in enumerate(U.list_devices()) if d.id == cam.info.id)
            vm = VideoMotion(idx)
        except Exception as e:  # noqa: BLE001
            out(f"Calibration needs the camera video (close OBS/Zoom/Camera app/PTZ preview): {e}")
            REPORT["calib_error"] = str(e)
            cam.close()
            return 4
        try:
            calib_tests(cam, t, U, vm)
        except Exception:  # noqa: BLE001
            out("Calibration crashed:\n" + traceback.format_exc())
            REPORT["calib_crash"] = traceback.format_exc()
        finally:
            for ax in list(cam.caps.relative):
                try:
                    cam.set_rel(ax, 0)
                except Exception:  # noqa: BLE001
                    pass
            try:
                t.node_set2(U.CC_PANTILT_RELATIVE, 0, 0, U.FLAGS_RELATIVE | U.FLAGS_MANUAL)
            except Exception:  # noqa: BLE001
                pass
            vm.close()
        cam.close()
        return 0
    if args.speed:
        try:
            idx = next(i for i, d in enumerate(U.list_devices()) if d.id == cam.info.id)
            vm = VideoMotion(idx)
        except Exception as e:  # noqa: BLE001
            out(f"Speed test needs the camera video (close OBS/Zoom/Camera app): {e}")
            REPORT["speed_error"] = str(e)
            cam.close()
            return 4
        try:
            speed_tests(cam, t, U, vm)
        except Exception:  # noqa: BLE001
            out("Speed tests crashed:\n" + traceback.format_exc())
            REPORT["speed_crash"] = traceback.format_exc()
        finally:
            for ax in list(cam.caps.relative):
                try:
                    cam.set_rel(ax, 0)
                except Exception:  # noqa: BLE001
                    pass
            vm.close()
        cam.close()
        return 0
    if args.move:
        vm = None
        try:
            idx = next(i for i, d in enumerate(U.list_devices()) if d.id == cam.info.id)
            vm = VideoMotion(idx)
            out("Video motion measurement: ON (camera video opened)")
        except Exception as e:  # noqa: BLE001
            out(f"Video motion measurement: off ({e})")
        REPORT["video_motion"] = vm is not None
        try:
            movement_tests(cam, t, U, vm)
        except Exception:  # noqa: BLE001
            out("Movement tests crashed:\n" + traceback.format_exc())
            REPORT["movement_crash"] = traceback.format_exc()
        finally:
            for ax in list(cam.caps.relative):
                try:
                    cam.set_rel(ax, 0)
                except Exception:  # noqa: BLE001
                    pass
            if vm is not None:
                vm.close()
    cam.close()
    return 0


def calib_tests(cam, t, U, vm) -> None:
    import numpy as np
    out("\n" + "=" * 78 + "\nCALIBRATION (camera moves and zooms; returns at the end)")
    cb: dict = {}
    REPORT["calib"] = cb

    # 1. node-addressed controls
    node = t.camera_node()
    cb["camera_node"] = node
    out(f"camera terminal node: {node}")
    nodes = {}
    if node is not None:
        for pid in range(20):
            e: dict = {}
            r = t.node_range(pid)
            if r:
                e["range"] = list(r)
            try:
                e["get"] = list(t.node_get(pid))
            except Exception as ex:  # noqa: BLE001
                e["get_error"] = err_str(ex)
            nodes[U.CC_NAMES[pid]] = e
            if "range" in e or "get" in e:
                out(f"  node {pid:2d} {U.CC_NAMES[pid]:22s} {e}")
    cb["node_controls"] = nodes

    # 2. diagonal with one PANTILT_RELATIVE command
    diag = {}
    if node is not None:
        for flags in (U.FLAGS_RELATIVE | U.FLAGS_MANUAL, U.FLAGS_RELATIVE, 0):
            res: dict = {}
            try:
                f0 = vm.frame()
                t.node_set2(U.CC_PANTILT_RELATIVE, 1, 1, flags)
                time.sleep(0.5)
                t.node_set2(U.CC_PANTILT_RELATIVE, 0, 0, flags)
                time.sleep(0.3)
                f1 = vm.frame()
                time.sleep(0.6)
                f2 = vm.frame()
                res["shift"] = vm.shift(f0, f1)
                res["drift_after_stop"] = vm.shift(f1, f2)
                t.node_set2(U.CC_PANTILT_RELATIVE, -1, -1, flags)
                time.sleep(0.5)
                t.node_set2(U.CC_PANTILT_RELATIVE, 0, 0, flags)
                time.sleep(0.5)
            except Exception as ex:  # noqa: BLE001
                res["error"] = err_str(ex)
                for ax in list(cam.caps.relative):
                    try:
                        cam.set_rel(ax, 0)
                    except Exception:  # noqa: BLE001
                        pass
            diag[f"0x{flags:x}"] = res
            out(f"  PANTILT_RELATIVE(+1,+1) flags 0x{flags:x}: {res}")
    cb["pantilt_node"] = diag

    # 3. fine zoom timing curve (each run starts from the end of the range)
    def settle(target, max_s=11.0):
        prev = vm.frame(2)
        base = float(np.mean(np.abs(vm.frame(2) - prev)))
        thresh = base * 3 + 0.8
        t0 = time.perf_counter()
        t.cc_set(U.CC_ZOOM, target, U.FLAGS_MANUAL)
        first = last = None
        while time.perf_counter() - t0 < max_s:
            f = vm.frame(2)
            now = time.perf_counter() - t0
            if float(np.mean(np.abs(f - prev))) > thresh:
                first = first if first is not None else now
                last = now
            prev = f
            if last is not None and now - last > 0.7:
                break
            if last is None and now > 2.0:
                break
        return (None if first is None else round(first, 2)), (None if last is None else round(last, 2))

    def goto_wait(z, secs):
        t.cc_set(U.CC_ZOOM, z, U.FLAGS_MANUAL)
        time.sleep(secs)

    zin, zout = [], []
    for target in (175, 250, 325, 400, 550, 700, 850, 1000):
        goto_wait(100, 9.0 if target > 600 else 7.0)
        st, en = settle(target)
        zin.append([target, st, en])
        out(f"  zoom 100 -> {target:4d}: start {st}s  done {en}s")
    for target in (925, 850, 775, 700, 550, 400, 250, 100):
        goto_wait(1000, 9.5)
        st, en = settle(target)
        zout.append([target, st, en])
        out(f"  zoom 1000 -> {target:4d}: start {st}s  done {en}s")
    cb["zoom_in_from_100"] = zin
    cb["zoom_out_from_1000"] = zout
    t.cc_set(U.CC_ZOOM, 100, U.FLAGS_MANUAL)


def speed_tests(cam, t, U, vm) -> None:
    """Pan/tilt speed vs zoom (video-measured) and diagonal independence."""
    import math

    from ptzcontrol.camera.base import Axis
    out("\n" + "=" * 78 + "\nSPEED TESTS (camera moves a little at several zoom levels and returns)")
    sp: dict = {}
    REPORT["speed"] = sp
    W, H = 320, 180                      # VideoMotion analysis size
    HFOV_WIDE, VFOV_WIDE = 82.1, 52.2    # PTZ Pro 2: 90 deg diagonal at wide (spec), 16:9
    z0 = t.cc_get(U.CC_ZOOM)[0]
    sp["start_zoom"] = z0

    def hfov(zoom):                      # optical 1x..10x over 100..1000 (assumed linear magnification)
        mag = 1 + (zoom - 100) / 900 * 9
        return 2 * math.degrees(math.atan(math.tan(math.radians(HFOV_WIDE / 2)) / mag)), \
            2 * math.degrees(math.atan(math.tan(math.radians(VFOV_WIDE / 2)) / mag))

    def pulse(axis, secs, direction=1):
        f0 = vm.frame()
        cam.set_rel(axis, direction)
        time.sleep(secs)
        cam.set_rel(axis, 0)
        time.sleep(0.5)
        f1 = vm.frame()
        return vm.shift(f0, f1)

    rows = []
    for zoom, secs in ((100, 0.6), (325, 0.4), (550, 0.3), (1000, 0.2)):
        t.cc_set(U.CC_ZOOM, zoom, U.FLAGS_MANUAL)
        time.sleep(3.0)
        hf, vf = hfov(zoom)
        dx, dy, resp = pulse(Axis.PAN, secs, +1)
        pulse(Axis.PAN, secs, -1)                                   # return
        tdx, tdy, tresp = pulse(Axis.TILT, secs, +1)
        pulse(Axis.TILT, secs, -1)
        row = {"zoom": zoom, "secs": secs, "pan_px": dx, "pan_resp": resp, "tilt_px": tdy, "tilt_resp": tresp,
               "pan_deg_s_est": round(abs(dx) * hf / W / secs, 2), "tilt_deg_s_est": round(abs(tdy) * vf / H / secs, 2)}
        rows.append(row)
        out(f"  zoom {zoom:4d}: pan {dx:7.1f}px in {secs}s (~{row['pan_deg_s_est']} deg/s)   "
            f"tilt {tdy:7.1f}px (~{row['tilt_deg_s_est']} deg/s)   resp {resp}/{tresp}")
    sp["by_zoom"] = rows

    # diagonal: separate PAN and TILT relative commands - do they cancel each other?
    t.cc_set(U.CC_ZOOM, 100, U.FLAGS_MANUAL)
    time.sleep(3.0)
    f0 = vm.frame()
    cam.set_rel(Axis.PAN, 1)
    time.sleep(0.05)
    cam.set_rel(Axis.TILT, 1)
    time.sleep(0.6)
    cam.set_rel(Axis.PAN, 0)
    cam.set_rel(Axis.TILT, 0)
    time.sleep(0.5)
    d = vm.shift(f0, vm.frame())
    cam.set_rel(Axis.PAN, -1)
    time.sleep(0.05)
    cam.set_rel(Axis.TILT, -1)
    time.sleep(0.6)
    cam.set_rel(Axis.PAN, 0)
    cam.set_rel(Axis.TILT, 0)
    sp["diagonal_shift"] = d
    out(f"  diagonal (pan then tilt started): shift {d}  -> {'BOTH move' if abs(d[0]) > 3 and abs(d[1]) > 3 else 'NOT independent'}")

    # zoom motor timing: one absolute command, watch the picture until it stops changing
    import numpy as np

    def zoom_time(target, max_s=10.0):
        prev = vm.frame(2)
        base = float(np.mean(np.abs(vm.frame(2) - prev)))      # noise level while still
        thresh = base * 3 + 0.8
        t0 = time.perf_counter()
        t.cc_set(U.CC_ZOOM, target, U.FLAGS_MANUAL)
        first = last = None
        trace = []
        while time.perf_counter() - t0 < max_s:
            f = vm.frame(2)
            now = time.perf_counter() - t0
            dif = float(np.mean(np.abs(f - prev)))
            prev = f
            trace.append((round(now, 2), round(dif, 1)))
            if dif > thresh:
                first = first if first is not None else now
                last = now
            if last is not None and now - last > 0.7:
                break
        return {"target": target, "start_s": None if first is None else round(first, 2),
                "end_s": None if last is None else round(last, 2), "noise": round(base, 2), "trace": trace}

    zt = []
    for frm, to in ((100, 1000), (1000, 100), (100, 550), (550, 1000), (1000, 550), (550, 100)):
        t.cc_set(U.CC_ZOOM, frm, U.FLAGS_MANUAL)
        time.sleep(6.0 if abs(to - frm) > 500 else 4.0)
        r = zoom_time(to)
        r["from"] = frm
        zt.append(r)
        out(f"  zoom {frm:4d} -> {to:4d}: starts after {r['start_s']}s, done after {r['end_s']}s")
    sp["zoom_timing"] = zt
    t.cc_set(U.CC_ZOOM, z0, U.FLAGS_MANUAL)


def movement_tests(cam, t, U, vm=None) -> None:
    from ptzcontrol.camera.base import Axis
    out("\n" + "=" * 78 + "\nMOVEMENT TESTS (the camera will move a little and come back)")
    mv: dict = {}
    REPORT["movement"] = mv

    def get(pid):
        try:
            return int(t.cc_get(pid)[0])
        except Exception:  # noqa: BLE001
            return None

    names = (("pan", U.CC_PAN), ("tilt", U.CC_TILT), ("zoom", U.CC_ZOOM), ("focus", U.CC_FOCUS))
    start = {n: get(p) for n, p in names}
    mv["start"] = start
    out(f"Start position: {start}")

    def timeline(pid, seconds):
        t0, pts = time.perf_counter(), []
        while time.perf_counter() - t0 < seconds:
            pts.append((round(time.perf_counter() - t0, 3), get(pid)))
            time.sleep(0.05)
        return pts

    def send_rel(prop, value, flags, style):
        t0 = time.perf_counter()
        cam.send_relative(prop, value, style, flags)
        return round((time.perf_counter() - t0) * 1000, 1)

    def safe_stop(prop, flags, style):
        try:
            send_rel(prop, 0, flags, style)
        except Exception:  # noqa: BLE001
            pass

    def stop_everything():
        """Send 0 with every call style and flag combination on every relative axis."""
        for prop in (U.CC_PAN_RELATIVE, U.CC_TILT_RELATIVE, U.CC_ZOOM_RELATIVE, U.CC_FOCUS_RELATIVE):
            for style in t.rel_styles:
                for flags in (U.FLAGS_MANUAL, U.FLAGS_RELATIVE | U.FLAGS_MANUAL, U.FLAGS_RELATIVE, 0):
                    safe_stop(prop, flags, style)

    # 1. which relative call style/flags actually moves pan, and does 0 stop it?
    rel = cam.caps.relative.get(Axis.PAN)
    variants = []
    if rel is not None:
        lo, hi = rel.speed_bounds()
        speed = max(lo, (lo + hi) // 2)
        for style in t.rel_styles:
            for flags in (U.FLAGS_MANUAL, U.FLAGS_RELATIVE | U.FLAGS_MANUAL, U.FLAGS_RELATIVE, 0):
                name = f"{style}_flags0x{flags:x}"
                res: dict = {"speed": speed}
                try:
                    before = get(U.CC_PAN)
                    f0 = vm.frame() if vm else None
                    res["latency_ms"] = send_rel(U.CC_PAN_RELATIVE, speed, flags, style)
                    res["during"] = timeline(U.CC_PAN, 0.6)
                    res["stop_latency_ms"] = send_rel(U.CC_PAN_RELATIVE, 0, flags, style)
                    res["after_stop"] = timeline(U.CC_PAN, 0.5)
                    res["before"] = before
                    last = res["after_stop"][-1][1]
                    res["moved_units"] = None if (last is None or before is None) else last - before
                    vals = [v for _t, v in res["after_stop"] if v is not None]
                    res["stopped"] = len(set(vals[-4:])) <= 1 if vals else None
                    if vm:
                        f1 = vm.frame()
                        time.sleep(0.6)
                        f2 = vm.frame()
                        res["video_shift"] = vm.shift(f0, f1)          # did it move?
                        res["video_drift_after_stop"] = vm.shift(f1, f2)  # did it keep moving?
                        if res["moved_units"] is None:
                            res["moved_units"] = res["video_shift"][0] if abs(res["video_shift"][0]) > 3 else 0
                        res["stopped"] = abs(res["video_drift_after_stop"][0]) < 3
                    if res.get("stopped") is False:
                        stop_everything()                                  # this variant can't stop!
                    send_rel(U.CC_PAN_RELATIVE, -speed, flags, style)      # go back
                    time.sleep(0.6)
                    send_rel(U.CC_PAN_RELATIVE, 0, flags, style)
                    if res.get("stopped") is False:
                        stop_everything()
                    time.sleep(0.4)
                except Exception as e:  # noqa: BLE001
                    res["error"] = err_str(e)
                    safe_stop(U.CC_PAN_RELATIVE, flags, style)
                variants.append((name, res))
                out(f"  pan relative {name:20s} -> moved={res.get('moved_units')} stopped={res.get('stopped')} "
                    f"err={res.get('error', '-')} lat={res.get('latency_ms')}ms")
        mv["pan_relative_variants"] = dict(variants)
        ok_variant = next((n for n, r in variants if r.get("moved_units") and r.get("stopped") is not False), None) \
            or next((n for n, r in variants if r.get("moved_units")), None)
        mv["working_variant"] = ok_variant
        out(f"  working relative variant: {ok_variant}")

        # 2. speed curve with the working variant
        if ok_variant:
            style = ok_variant.split("_flags")[0]
            flags = int(ok_variant.split("0x")[1], 16)
            curve = []
            for sp in sorted({lo, max(lo, hi // 4), max(lo, hi // 2), hi}):
                b = get(U.CC_PAN)
                f0 = vm.frame() if vm else None
                send_rel(U.CC_PAN_RELATIVE, sp, flags, style)
                time.sleep(0.5)
                send_rel(U.CC_PAN_RELATIVE, 0, flags, style)
                time.sleep(0.4)
                a = get(U.CC_PAN)
                pt = {"speed": sp, "units_in_0.5s": None if a is None or b is None else a - b}
                if vm:
                    pt["video_px_in_0.5s"] = vm.shift(f0, vm.frame())[0]
                curve.append(pt)
                send_rel(U.CC_PAN_RELATIVE, -sp, flags, style)
                time.sleep(0.5)
                send_rel(U.CC_PAN_RELATIVE, 0, flags, style)
                time.sleep(0.4)
            mv["pan_speed_curve"] = curve
            out(f"  pan speed curve: {curve}")

    # 3. combined pan/tilt (diagonals)
    if cam.caps.combined_pantilt:
        try:
            r = cam.caps.relative[Axis.TILT]
            sp = max(1, sum(r.speed_bounds()) // 2)
            b = (get(U.CC_PAN), get(U.CC_TILT))
            f0 = vm.frame() if vm else None
            cam.set_rel_pantilt(sp, sp)
            time.sleep(0.5)
            cam.set_rel_pantilt(0, 0)
            time.sleep(0.4)
            a = (get(U.CC_PAN), get(U.CC_TILT))
            if vm:
                mv["pantilt_video_shift"] = vm.shift(f0, vm.frame())
            cam.set_rel_pantilt(-sp, -sp)
            time.sleep(0.5)
            cam.set_rel_pantilt(0, 0)
            mv["pantilt_relative"] = {"before": b, "after": a, "still_combined": cam.caps.combined_pantilt}
            out(f"  combined pan/tilt: before={b} after={a}")
        except Exception as e:  # noqa: BLE001
            mv["pantilt_relative"] = {"error": err_str(e)}
            cam.set_rel_pantilt(0, 0)

    # 4. tilt relative
    if Axis.TILT in cam.caps.relative:
        try:
            r = cam.caps.relative[Axis.TILT]
            sp = max(1, sum(r.speed_bounds()) // 2)
            b = get(U.CC_TILT)
            f0 = vm.frame() if vm else None
            cam.set_rel(Axis.TILT, sp)
            tl = timeline(U.CC_TILT, 0.5)
            cam.set_rel(Axis.TILT, 0)
            time.sleep(0.4)
            a = get(U.CC_TILT)
            if vm:
                mv["tilt_video_shift"] = vm.shift(f0, vm.frame())
            cam.set_rel(Axis.TILT, -sp)
            time.sleep(0.5)
            cam.set_rel(Axis.TILT, 0)
            mv["tilt_relative"] = {"speed": sp, "before": b, "after": a, "timeline": tl}
            out(f"  tilt relative: before={b} after={a}")
        except Exception as e:  # noqa: BLE001
            mv["tilt_relative"] = {"error": err_str(e)}

    # 5. absolute moves + timing
    for name, pid, axis in (("pan", U.CC_PAN, Axis.PAN), ("tilt", U.CC_TILT, Axis.TILT), ("zoom", U.CC_ZOOM, Axis.ZOOM)):
        rng = cam.caps.absolute.get(axis)
        if rng is None or start.get(name) is None:
            continue
        try:
            delta = max(rng.step, rng.span // 10)
            tgt = rng.clamp(start[name] + delta if start[name] + delta <= rng.max else start[name] - delta)
            t0 = time.perf_counter()
            t.cc_set(pid, tgt, U.FLAGS_MANUAL)
            tl = timeline(pid, 2.0)
            arrive = next((ts for ts, v in tl if v == tgt), None)
            mv[f"{name}_absolute"] = {"from": start[name], "to": tgt, "set_ms": round((time.perf_counter() - t0) * 1000),
                                      "arrived_at_s": arrive, "timeline": tl[::2]}
            out(f"  {name} absolute {start[name]} -> {tgt}: arrived at {arrive}s")
        except Exception as e:  # noqa: BLE001
            mv[f"{name}_absolute"] = {"error": err_str(e)}

    # 6. zoom relative
    if Axis.ZOOM in cam.caps.relative:
        try:
            r = cam.caps.relative[Axis.ZOOM]
            sp = r.speed_bounds()[1]
            b = get(U.CC_ZOOM)
            cam.set_rel(Axis.ZOOM, sp)
            tl = timeline(U.CC_ZOOM, 0.6)
            cam.set_rel(Axis.ZOOM, 0)
            time.sleep(0.3)
            a = get(U.CC_ZOOM)
            mv["zoom_relative"] = {"speed": sp, "before": b, "after": a, "timeline": tl}
            out(f"  zoom relative: before={b} after={a}")
        except Exception as e:  # noqa: BLE001
            mv["zoom_relative"] = {"error": err_str(e)}
            try:
                cam.set_rel(Axis.ZOOM, 0)
            except Exception:  # noqa: BLE001
                pass

    stop_everything()
    # back to start (only axes with absolute control)
    for name, pid in names[:3]:
        if start.get(name) is not None:
            try:
                t.cc_set(pid, start[name], U.FLAGS_MANUAL)
            except Exception:  # noqa: BLE001
                pass
    time.sleep(2.0)
    mv["end"] = {n: get(p) for n, p in names[:3]}
    out(f"Returned to: {mv['end']}")


if __name__ == "__main__":
    code = 1
    try:
        code = main()
    except Exception:  # noqa: BLE001
        out("PROBE FAILED:\n" + traceback.format_exc())
        REPORT["crash"] = traceback.format_exc()
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    d = log_dir()
    (d / f"probe-{stamp}.txt").write_text("\n".join(LINES), encoding="utf-8")
    (d / f"probe-{stamp}.json").write_text(json.dumps(REPORT, indent=1, default=str), encoding="utf-8")
    (d / "probe-latest.json").write_text(json.dumps(REPORT, indent=1, default=str), encoding="utf-8")
    out(f"\nReport saved to {d / f'probe-{stamp}.txt'}")
    sys.exit(code)
