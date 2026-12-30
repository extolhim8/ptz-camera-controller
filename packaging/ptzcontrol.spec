# PyInstaller spec - build with build.bat (onedir: fast start, easy to zip)
from pathlib import Path

ROOT = Path(SPECPATH).parent
block_cipher = None

# PyInstaller's default manifest + "DPI aware". Without it the splash shrinks and jumps while the
# app loads on a laptop with 125 % scaling (Windows re-scales it when Qt starts; measured 2026-12-12).
MANIFEST = """<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<assembly xmlns="urn:schemas-microsoft-com:asm.v1" manifestVersion="1.0">
  <compatibility xmlns="urn:schemas-microsoft-com:compatibility.v1">
    <application>
      <supportedOS Id="{e2011457-1546-43c5-a5fe-008deee3d3f0}"></supportedOS>
      <supportedOS Id="{35138b9a-5d96-4fbd-8e2d-a2440225f93a}"></supportedOS>
      <supportedOS Id="{4a2f28e3-53b9-4441-ba9c-d69d4a4a6e38}"></supportedOS>
      <supportedOS Id="{1f676c76-80e1-4239-95bb-83d0f6d0da78}"></supportedOS>
      <supportedOS Id="{8e0f7a12-bfb3-4fe8-b9a5-48fd50a15a9a}"></supportedOS>
    </application>
  </compatibility>
  <application xmlns="urn:schemas-microsoft-com:asm.v3">
    <windowsSettings>
      <dpiAware xmlns="http://schemas.microsoft.com/SMI/2005/WindowsSettings">true/pm</dpiAware>
      <dpiAwareness xmlns="http://schemas.microsoft.com/SMI/2016/WindowsSettings">PerMonitorV2, PerMonitor</dpiAwareness>
      <longPathAware xmlns="http://schemas.microsoft.com/SMI/2016/WindowsSettings">true</longPathAware>
    </windowsSettings>
  </application>
</assembly>
"""

a = Analysis(
    [str(ROOT / "packaging" / "launcher.py")],
    pathex=[str(ROOT / "src")],
    datas=[(str(p), "models") for p in (ROOT / "models").glob("*.onnx")]
          + [(str(ROOT / "assets" / "icon.png"), "assets")],
    hiddenimports=["comtypes", "comtypes.persist", "obsws_python", "mss",
                   "pynput.keyboard._win32", "pynput.mouse._win32"],
    excludes=["tkinter", "matplotlib", "PySide6.QtWebEngineCore", "PySide6.QtWebEngineWidgets",
              "PySide6.Qt3DCore", "PySide6.QtQuick", "PySide6.QtQml", "PySide6.QtMultimedia"],
    noarchive=False,
)
pyz = PYZ(a.pure, cipher=block_cipher)
# The picture that appears right after the double-click, before Python starts (src/ptzcontrol/ui/splash.py
# changes its text and closes it). Made by tools/make_splash.py. text_* = TEXT_* in ui/splash.py;
# a negative size means pixels.
splash = Splash(str(ROOT / "assets" / "splash.png"), binaries=a.binaries, datas=a.datas,
                text_pos=(40, 306), text_size=-17, text_color="#e0e0e0",
                text_default="Starting PTZ Controller...", minify_script=True, always_on_top=False)
exe = EXE(pyz, a.scripts, splash, [], exclude_binaries=True, name="PTZController",
          icon=str(ROOT / "assets" / "icon.ico"), console=False, upx=False, manifest=MANIFEST)
coll = COLLECT(exe, a.binaries, a.datas, splash.binaries, strip=False, upx=False, name="PTZController")
