"""Try camera controls straight on the driver (CreateFile + IOCTL_KS_PROPERTY), node-addressed.

Used to find a way to send the combined PANTILT_RELATIVE (diagonals) on the PTZ Pro 2.
Writes data/logs/ksdirect-latest.txt. The camera may move briefly (diagonal test).
"""
from __future__ import annotations

import sys
import time
import traceback
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "tools"))

from ptzcontrol.paths import log_dir  # noqa: E402

LINES = []


def out(s=""):
    print(s, flush=True)
    LINES.append(str(s))


def main():
    from ctypes import c_ubyte

    from ptzcontrol.camera import uvc_windows as U
    from ptzcontrol.camera.registry import pick_camera
    from probe_camera import VideoMotion, err_str

    devs = U.list_devices()
    info = pick_camera(devs, "")
    out(f"device: {info.name} {info.id}")
    t = U.KsFileTransport(info.id)
    node = t.camera_node()
    out(f"camera terminal node: {node}")
    for name, pid in (("ZOOM", U.CC_ZOOM), ("PAN_REL", U.CC_PAN_RELATIVE), ("TILT_REL", U.CC_TILT_RELATIVE),
                      ("PANTILT_REL", U.CC_PANTILT_RELATIVE), ("PANTILT", U.CC_PANTILT), ("PAN", U.CC_PAN)):
        try:
            r = t.node_range(pid)
        except Exception as e:  # noqa: BLE001
            r = f"ERR {err_str(e)}"
        try:
            g = t.node_get(pid)
        except Exception as e:  # noqa: BLE001
            g = f"ERR {err_str(e)}"
        out(f"  node {name:12s} range={r} get={g}")
    # filter-level GET with a node-sized output buffer
    req = t._req(U.PROPSETID_VIDCAP_CAMERACONTROL, U.CC_ZOOM, U.KSPROPERTY_TYPE_GET)
    buf = (c_ubyte * 64)()
    try:
        n = t._ks(req, buf)
        out(f"  filter GET zoom, 64-byte out: n={n} {bytes(buf)[:n].hex()}")
    except Exception as e:  # noqa: BLE001
        out(f"  filter GET zoom, 64-byte out: ERR {err_str(e)}")

    out("filter-level (40-byte S2 buffers):")
    for name, pid in (("ZOOM", U.CC_ZOOM), ("PAN_REL", U.CC_PAN_RELATIVE), ("TILT_REL", U.CC_TILT_RELATIVE),
                      ("PANTILT_REL", U.CC_PANTILT_RELATIVE), ("PANTILT", U.CC_PANTILT), ("PAN", U.CC_PAN)):
        try:
            r = t.ks_range(U.PROPSETID_VIDCAP_CAMERACONTROL, pid)
        except Exception as e:  # noqa: BLE001
            r = f"ERR {err_str(e)}"
        try:
            g = t.ks_get(U.PROPSETID_VIDCAP_CAMERACONTROL, pid)
        except Exception as e:  # noqa: BLE001
            g = f"ERR {err_str(e)}"
        out(f"  {name:12s} range={r} get={g}")
    vm = None
    try:
        idx = next(i for i, d in enumerate(devs) if d.id == info.id)
        vm = VideoMotion(idx)
    except Exception as e:  # noqa: BLE001
        out(f"video: off ({e})")
    for flags in (U.FLAGS_RELATIVE | U.FLAGS_MANUAL, U.FLAGS_RELATIVE, 0):
        try:
            f0 = vm.frame() if vm else None
            t.ks_set2(U.CC_PANTILT_RELATIVE, 1, 1, flags)
            time.sleep(0.5)
            t.ks_set2(U.CC_PANTILT_RELATIVE, 0, 0, flags)
            time.sleep(0.3)
            if vm:
                f1 = vm.frame()
                time.sleep(0.6)
                f2 = vm.frame()
                out(f"  FILTER PANTILT_REL(+1,+1) 0x{flags:x}: shift={vm.shift(f0, f1)} drift={vm.shift(f1, f2)}")
            t.ks_set2(U.CC_PANTILT_RELATIVE, -1, -1, flags)
            time.sleep(0.5)
            t.ks_set2(U.CC_PANTILT_RELATIVE, 0, 0, flags)
            time.sleep(0.4)
        except Exception as e:  # noqa: BLE001
            out(f"  FILTER PANTILT_REL 0x{flags:x}: ERR {err_str(e)}")
    for flags in (U.FLAGS_RELATIVE | U.FLAGS_MANUAL,):
        try:
            f0 = vm.frame() if vm else None
            t.node_set2(U.CC_PANTILT_RELATIVE, 1, 1, flags)
            time.sleep(0.5)
            t.node_set2(U.CC_PANTILT_RELATIVE, 0, 0, flags)
            time.sleep(0.3)
            if vm:
                f1 = vm.frame()
                time.sleep(0.6)
                f2 = vm.frame()
                out(f"  node PANTILT_REL(+1,+1) 0x{flags:x}: shift={vm.shift(f0, f1)} drift={vm.shift(f1, f2)}")
            t.node_set2(U.CC_PANTILT_RELATIVE, -1, -1, flags)
            time.sleep(0.5)
            t.node_set2(U.CC_PANTILT_RELATIVE, 0, 0, flags)
            time.sleep(0.4)
        except Exception as e:  # noqa: BLE001
            out(f"  node PANTILT_REL 0x{flags:x}: ERR {err_str(e)}")
    if vm:
        vm.close()
    t.close()


if __name__ == "__main__":
    try:
        main()
    except Exception:  # noqa: BLE001
        out(traceback.format_exc())
    (log_dir() / "ksdirect-latest.txt").write_text("\n".join(LINES), encoding="utf-8")
