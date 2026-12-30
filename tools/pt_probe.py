"""READ-ONLY: do any Logitech peripheral-XU values follow pan/tilt? (no XU writes)
Moves pan right/left and tilt up/down briefly with the standard relative control and prints
selectors 15, 18, 20-23 after each move.  -> data/logs/ptprobe-latest.txt
"""
from __future__ import annotations

import sys
import time
import traceback
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from ptzcontrol.camera.base import Axis  # noqa: E402
from ptzcontrol.paths import log_dir  # noqa: E402

LINES: list[str] = []
SELS = (15, 18, 20, 21, 22, 23)


def out(s: str = "") -> None:
    print(s, flush=True)
    LINES.append(str(s))


def main() -> int:
    if sys.platform != "win32":
        return 1
    from ptzcontrol.camera import registry
    from ptzcontrol.camera import uvc_windows as U

    registry.thread_init()
    cam = registry.create_camera("uvc", "")
    cam.open()
    t, node, g = cam._t, cam._lxu_node, U.XU_LOGITECH_PERIPHERAL

    def snap(label: str) -> None:
        vals = []
        for sel in SELS:
            try:
                d = t.xu_get(g, node, sel)
                if len(d) == 2:
                    vals.append(f"{sel}={int.from_bytes(d, 'little', signed=True)}")
                elif sel == 15:
                    vals.append(f"15=[{','.join(str(int.from_bytes(d[i:i + 2], 'little', signed=True)) for i in range(0, len(d), 2))}]")
                else:
                    vals.append(f"{sel}={d.hex()}")
            except Exception as e:  # noqa: BLE001
                vals.append(f"{sel}=ERR")
        out(f"{label:22s} " + "  ".join(vals))

    def move(axis, v, secs):
        cam.set_rel(Axis.TILT if axis == Axis.PAN else Axis.PAN, 0)
        cam.set_rel(axis, v)
        for _ in range(int(secs / 0.25)):
            time.sleep(0.25)
            snap(f"  moving {axis.value} {v:+d}")
        cam.set_rel(axis, 0)
        time.sleep(0.1)
        cam.set_rel(axis, 0)
        time.sleep(0.8)

    try:
        out(f"pt_probe {time.strftime('%Y-%m-%d %H:%M:%S')}  node {node}")
        if node is None:
            return 2
        snap("start")
        move(Axis.PAN, 1, 1.0)
        snap("after pan +1 1s")
        move(Axis.PAN, -1, 1.0)
        snap("after pan -1 1s")
        move(Axis.TILT, 1, 0.5)
        snap("after tilt +1 0.5s")
        move(Axis.TILT, -1, 0.5)
        snap("after tilt -1 0.5s")
        cam.set_abs(Axis.ZOOM, 400)
        time.sleep(6)
        snap("after zoom 400")
        cam.set_abs(Axis.ZOOM, 100)
        time.sleep(6)
        snap("after zoom 100")
        return 0
    except Exception as e:  # noqa: BLE001
        out(f"ERROR {e!r}\n{traceback.format_exc()}")
        return 9
    finally:
        for ax in (Axis.PAN, Axis.TILT):
            try:
                cam.set_rel(ax, 0)
            except Exception:  # noqa: BLE001
                pass
        cam.close()
        (log_dir() / "ptprobe-latest.txt").write_text("\n".join(LINES) + "\n", encoding="utf-8")


if __name__ == "__main__":
    sys.exit(main())
