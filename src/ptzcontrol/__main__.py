"""Entry point:  python -m ptzcontrol [--mock] [--camera NAME] [--source obs|device|screen|mock]"""
from __future__ import annotations

import argparse
import sys

from . import APP_ID, APP_NAME, __version__


def parse_args(argv=None):
    ap = argparse.ArgumentParser(prog="ptzcontrol", description=f"{APP_NAME} {__version__}")
    ap.add_argument("--mock", action="store_true", help="use the simulated camera + stage (no hardware)")
    ap.add_argument("--camera", default="", help="camera name (substring) to control")
    ap.add_argument("--source", default="", help="tracker video source: none|obs|device|screen|direct|mock")
    ap.add_argument("--verbose", "-v", action="store_true", help="debug logging")
    ap.add_argument("--version", action="version", version=f"{APP_NAME} {__version__}")
    return ap.parse_args(argv)


def _before_first_window() -> None:
    """Things Windows wants to know before the program opens any window."""
    if sys.platform != "win32":
        return
    try:
        import ctypes
        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID(APP_ID)
    except Exception:  # noqa: BLE001
        pass
    import comtypes  # noqa: F401  - initialise COM (STA) on the GUI thread before Qt does


def main(argv=None) -> int:
    args = parse_args(argv)
    _before_first_window()
    from .ui.splash import Splash
    splash = Splash()                   # on screen before the slow imports below
    try:
        splash.status("Loading")
        from .ui.app import run         # slow: OpenCV, numpy, the tracker...
        return run(args, splash)
    finally:
        splash.close()                  # also when something went wrong: never leave it behind


if __name__ == "__main__":
    sys.exit(main())
