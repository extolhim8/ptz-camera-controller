"""Draw assets/splash.png, the picture PTZController.exe shows while it starts.

    python tools/make_splash.py [out.png]

Run it again after changing the version number or ui/splash.py (tests/test_splash.py checks).
The status text ("Loading...") is not in the picture: the exe writes it at splash.TEXT_POS.
"""
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
if sys.platform == "win32":
    os.environ["QT_QPA_PLATFORM"] = "windows"   # real fonts ("offscreen" draws boxes); opens no window

from PySide6.QtGui import QFontDatabase, QGuiApplication  # noqa: E402

from ptzcontrol import __version__  # noqa: E402
from ptzcontrol.ui import splash  # noqa: E402


def main() -> int:
    out = Path(sys.argv[1]) if len(sys.argv) > 1 else ROOT / "assets" / "splash.png"
    app = QGuiApplication.instance() or QGuiApplication([])
    if "Segoe UI" not in QFontDatabase.families():
        print("The Segoe UI font is missing here - run this on Windows")
        return 1
    img = splash.render_splash()
    img.setText("Version", __version__)         # lets the test notice an outdated picture
    if not img.save(str(out), "PNG"):
        print(f"could not write {out}")
        return 1
    print(f"{out}  {img.width()} x {img.height()}, version {__version__}")
    del app
    return 0


if __name__ == "__main__":
    sys.exit(main())
