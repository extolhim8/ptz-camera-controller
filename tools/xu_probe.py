"""READ-ONLY probe of Logitech extension units (no XU writes; the camera only zooms via the
standard control). Looks for a live zoom read-back: GETs every selector of the video-pipe and
peripheral units, then samples them during a zoom move.

    python tools/xu_probe.py        -> data/logs/xuprobe-latest.txt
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


def out(s: str = "") -> None:
    print(s, flush=True)
    LINES.append(str(s))


def main() -> int:
    if sys.platform != "win32":
        return 1
    from comtypes import GUID

    from ptzcontrol.camera import registry
    from ptzcontrol.camera import uvc_windows as U

    units = {
        "device_info": GUID("{69678EE4-410F-40DB-A850-7420D7D8240E}"),
        "videopipe": GUID("{49E40215-F434-47FE-B158-0E885023E51B}"),
        "test_debug": GUID("{1F5D4CA9-DE11-4487-840D-50933C8EC8D1}"),
        "peripheral": U.XU_LOGITECH_PERIPHERAL,
    }
    registry.thread_init()
    cam = registry.create_camera("uvc", "")
    cam.open()
    try:
        t = cam._t
        out(f"xu_probe {time.strftime('%Y-%m-%d %H:%M:%S')}  {cam.info.name}  transport {t.name}")
        found = {}
        for name, g in units.items():
            node = t.xu_node(g)
            out(f"{name}: node {node}")
            if node is None or name == "test_debug":      # never touch the debug unit's registers
                continue
            found[name] = (g, node)
            for sel in range(1, 24):
                try:
                    d = t.xu_get(g, node, sel)
                    out(f"  sel {sel:2d}: {len(d):2d} bytes {d.hex()}")
                except Exception as e:  # noqa: BLE001
                    if "not found" not in str(e).lower():
                        out(f"  sel {sel:2d}: {e}")
        watch = []
        for name, (g, node) in found.items():
            if name == "test_debug":
                continue
            for sel in range(1, 24):
                try:
                    t.xu_get(g, node, sel)
                    watch.append((name, g, node, sel))
                except Exception:  # noqa: BLE001
                    pass
        out("\nzoom 100 -> 600 (standard control); sampling readable selectors every 0.5 s")
        cam.set_abs(Axis.ZOOM, 100)
        time.sleep(9.0)
        base = {w: t.xu_get(w[1], w[2], w[3]) for w in watch}
        cam.set_abs(Axis.ZOOM, 600)
        t0 = time.monotonic()
        changes: dict = {}
        while time.monotonic() - t0 < 9.0:
            time.sleep(0.5)
            for w in watch:
                try:
                    d = t.xu_get(w[1], w[2], w[3])
                except Exception:  # noqa: BLE001
                    continue
                if d != base[w]:
                    changes.setdefault(w, []).append((round(time.monotonic() - t0, 1), d.hex()))
        for w, seq in changes.items():
            out(f"  {w[0]} sel {w[3]} changed: {seq[:20]}")
        if not changes:
            out("  no XU value changed during the zoom move")
        cam.set_abs(Axis.ZOOM, 100)
        return 0
    except Exception as e:  # noqa: BLE001
        out(f"ERROR {e!r}\n{traceback.format_exc()}")
        return 9
    finally:
        cam.close()
        (log_dir() / "xuprobe-latest.txt").write_text("\n".join(LINES) + "\n", encoding="utf-8")


if __name__ == "__main__":
    sys.exit(main())
