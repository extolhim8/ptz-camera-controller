"""After PyInstaller: finish dist/PTZController and zip it.

    python tools/package_portable.py [--with-settings]

Adds portable.txt (settings stay in the folder) and README-PORTABLE.txt; with
--with-settings also copies data/config.json (this PC's settings) into the folder.
Writes dist/PTZController-v<version>-win64.zip (without logs).
"""
from __future__ import annotations

import shutil
import sys
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from ptzcontrol import __version__  # noqa: E402


def main() -> int:
    app = ROOT / "dist" / "PTZController"
    exe = app / "PTZController.exe"
    if not exe.exists():
        print(f"missing {exe} - run PyInstaller first")
        return 1
    (app / "portable.txt").write_text("portable\n", encoding="ascii")
    shutil.copy2(ROOT / "packaging" / "README-PORTABLE.txt", app / "README-PORTABLE.txt")
    if "--with-settings" in sys.argv and (ROOT / "data" / "config.json").exists():
        (app / "data").mkdir(exist_ok=True)
        shutil.copy2(ROOT / "data" / "config.json", app / "data" / "config.json")
        print("copied this PC's settings (data/config.json)")
    models = list(app.rglob("*.onnx"))
    print(f"models bundled: {[m.name for m in models]}")
    if not models:
        print("WARNING: no detector model in the build - Auto Track would not work")
    out = ROOT / "dist" / f"PTZController-v{__version__}-win64.zip"
    if out.exists():
        out.unlink()
    n = 0
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED, compresslevel=6) as z:
        for p in sorted(app.rglob("*")):
            rel = p.relative_to(app.parent)
            if p.is_dir() or "logs" in rel.parts:
                continue
            z.write(p, rel.as_posix())
            n += 1
    size = sum(p.stat().st_size for p in app.rglob("*") if p.is_file())
    print(f"folder: {size / 1e6:.0f} MB, {n} files")
    print(f"ZIP: {out}  ({out.stat().st_size / 1e6:.0f} MB)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
