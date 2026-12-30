"""Download the person-detection models into ./models (skips files that are already there).

YOLOX by Megvii, Apache-2.0: https://github.com/Megvii-BaseDetection/YOLOX
"""
from __future__ import annotations

import hashlib
import sys
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
BASE = "https://github.com/Megvii-BaseDetection/YOLOX/releases/download/0.1.1rc0/"
MODELS = {
    "yolox_tiny.onnx": "427cc366d34e27ff7a03e2899b5e3671425c262ea2291f88bb942bc1cc70b0f7",
    "yolox_nano.onnx": "c789161ed43c8269fcd4e67c67eeeb4e80c622da2eb296a20bc6007bd18a0b7d",
}


def sha256(p: Path) -> str:
    h = hashlib.sha256()
    with p.open("rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def main() -> int:
    dest = ROOT / "models"
    dest.mkdir(exist_ok=True)
    ok = True
    for name, digest in MODELS.items():
        p = dest / name
        if p.exists() and sha256(p) == digest:
            print(f"  {name}: OK")
            continue
        print(f"  downloading {name} ...", flush=True)
        tmp = p.with_suffix(".part")
        try:
            urllib.request.urlretrieve(BASE + name, tmp)
            if sha256(tmp) != digest:
                raise ValueError("checksum mismatch")
            tmp.replace(p)
            print(f"  {name}: downloaded")
        except Exception as e:  # noqa: BLE001
            ok = False
            print(f"  {name}: FAILED ({e}) - tracking needs at least one model")
            if tmp.exists():
                tmp.unlink()
    return 0 if ok or any((dest / n).exists() for n in MODELS) else 1


if __name__ == "__main__":
    sys.exit(main())
