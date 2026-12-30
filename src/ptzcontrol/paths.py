"""Filesystem locations.

Rules:
- Running from source (dev): everything lives in <repo>/data (gitignored) so it is
  easy to inspect logs/config while developing.
- Frozen build (PyInstaller): if a file named ``portable.txt`` sits next to the exe,
  data goes to <exe dir>/data (USB-stick friendly). Otherwise the per-user app-data dir.
- ``PTZ_DATA_DIR`` env var overrides everything.
"""
from __future__ import annotations

import os
import sys
from pathlib import Path

from . import APP_ID


def is_frozen() -> bool:
    return bool(getattr(sys, "frozen", False))


def app_root() -> Path:
    """Directory of the exe (frozen) or the repository root (source)."""
    if is_frozen():
        return Path(sys.executable).resolve().parent
    return Path(__file__).resolve().parents[2]


def resource_dir() -> Path:
    """Where bundled read-only resources (models/, assets/) live."""
    meipass = getattr(sys, "_MEIPASS", None)
    if is_frozen() and meipass:
        return Path(meipass)
    return app_root()


def is_portable() -> bool:
    return (app_root() / "portable.txt").exists()


def data_dir() -> Path:
    env = os.environ.get("PTZ_DATA_DIR")
    if env:
        p = Path(env)
    elif not is_frozen() or is_portable():
        p = app_root() / "data"
    elif sys.platform == "win32":
        p = Path(os.environ.get("APPDATA", str(Path.home()))) / APP_ID
    elif sys.platform == "darwin":
        p = Path.home() / "Library" / "Application Support" / APP_ID
    else:
        p = Path(os.environ.get("XDG_CONFIG_HOME", str(Path.home() / ".config"))) / APP_ID
    p.mkdir(parents=True, exist_ok=True)
    return p


def log_dir() -> Path:
    p = data_dir() / "logs"
    p.mkdir(parents=True, exist_ok=True)
    return p


def config_path() -> Path:
    return data_dir() / "config.json"


def find_model(filename: str) -> Path | None:
    """Look for a model file in the usual places."""
    for base in (app_root() / "models", resource_dir() / "models", data_dir() / "models"):
        p = base / filename
        if p.exists():
            return p
    return None
