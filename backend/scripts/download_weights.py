"""Download pretrained Real-ESRGAN weights from the official GitHub release.

Usage (from backend/):
    python scripts/download_weights.py                 # model from MODEL_NAME (default realesr-general-x4v3)
    python scripts/download_weights.py --all           # every registered model
    python scripts/download_weights.py --model RealESRGAN_x4plus

Each file is checked against a pinned SHA-256 before it is kept.
Uses only the standard library, so it runs before `pip install`.
"""

from __future__ import annotations

import argparse
import hashlib
import os
import sys
import urllib.request
from pathlib import Path

BACKEND_DIR = Path(__file__).resolve().parent.parent

# Kept in sync with app/models.py (duplicated so this script needs no torch).
MODELS = {
    "realesr-general-x4v3": (
        "https://github.com/xinntao/Real-ESRGAN/releases/download/v0.2.5.0/realesr-general-x4v3.pth",
        "8dc7edb9ac80ccdc30c3a5dca6616509367f05fbc184ad95b731f05bece96292",
    ),
    "RealESRGAN_x4plus": (
        "https://github.com/xinntao/Real-ESRGAN/releases/download/v0.1.0/RealESRGAN_x4plus.pth",
        "4fa0d38905f75ac06eb49a7951b426670021be3018265fd191d2125df9d682f1",
    ),
}


def sha256_of(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def download(name: str, dest_dir: Path) -> Path:
    url, expected = MODELS[name]
    dest = dest_dir / url.rsplit("/", 1)[-1]
    if dest.is_file() and sha256_of(dest) == expected:
        print(f"{name}: already present at {dest}")
        return dest

    dest_dir.mkdir(parents=True, exist_ok=True)
    tmp = dest.with_suffix(dest.suffix + ".part")
    print(f"{name}: downloading {url}")
    with urllib.request.urlopen(url, timeout=60) as resp, tmp.open("wb") as out:
        while chunk := resp.read(1 << 20):
            out.write(chunk)

    actual = sha256_of(tmp)
    if actual != expected:
        tmp.unlink(missing_ok=True)
        raise SystemExit(f"{name}: checksum mismatch (expected {expected}, got {actual})")
    tmp.replace(dest)
    print(f"{name}: saved to {dest}")
    return dest


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--model", choices=sorted(MODELS), default=os.getenv("MODEL_NAME", "realesr-general-x4v3"))
    parser.add_argument("--all", action="store_true", help="download every registered model")
    parser.add_argument("--dest", type=Path, default=Path(os.getenv("MODEL_DIR", BACKEND_DIR / "weights")))
    args = parser.parse_args()

    names = sorted(MODELS) if args.all else [args.model]
    for name in names:
        download(name, args.dest)
    return 0


if __name__ == "__main__":
    sys.exit(main())
