"""Runtime settings, read from environment variables.

Every setting has a default that works for local development, so the app runs
with no configuration at all. A `.env` file in `backend/` is loaded if present
(see `.env.example`).
"""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path

try:  # python-dotenv is optional at runtime; containers pass real env vars.
    from dotenv import load_dotenv

    load_dotenv(Path(__file__).resolve().parent.parent / ".env")
except ImportError:  # pragma: no cover
    pass

BACKEND_DIR = Path(__file__).resolve().parent.parent


def _int(name: str, default: int) -> int:
    raw = os.getenv(name)
    if raw is None or raw.strip() == "":
        return default
    try:
        value = int(raw)
    except ValueError as exc:
        raise ValueError(f"{name} must be an integer, got {raw!r}") from exc
    if value < 0:
        raise ValueError(f"{name} must be >= 0, got {value}")
    return value


def _list(name: str, default: list[str]) -> list[str]:
    raw = os.getenv(name)
    if raw is None or raw.strip() == "":
        return default
    return [item.strip().rstrip("/") for item in raw.split(",") if item.strip()]


@dataclass(frozen=True)
class Settings:
    # Comma-separated list of origins allowed to call the API from a browser.
    cors_origins: list[str] = field(
        default_factory=lambda: _list("CORS_ORIGINS", ["http://localhost:3000"])
    )
    # Which pretrained Real-ESRGAN model to load. See app/models.py for choices.
    model_name: str = field(
        default_factory=lambda: os.getenv("MODEL_NAME", "realesr-general-x4v3")
    )
    # Folder holding the downloaded .pth weight files.
    model_dir: Path = field(
        default_factory=lambda: Path(os.getenv("MODEL_DIR", str(BACKEND_DIR / "weights")))
    )
    # "cpu", "cuda", or "auto" (cuda if available, else cpu).
    device: str = field(default_factory=lambda: os.getenv("DEVICE", "cpu"))
    # Upload limits. Uploads over the byte limit get 413; images over the
    # dimension limits get 400. Output is 4x larger on each side.
    max_upload_bytes: int = field(
        default_factory=lambda: _int("MAX_UPLOAD_MB", 10) * 1024 * 1024
    )
    max_input_side: int = field(default_factory=lambda: _int("MAX_INPUT_SIDE", 1024))
    max_input_pixels: int = field(
        default_factory=lambda: _int("MAX_INPUT_PIXELS", 1024 * 1024)
    )
    # Images are processed in square tiles to bound memory. 0 disables tiling.
    tile_size: int = field(default_factory=lambda: _int("TILE_SIZE", 256))
    tile_pad: int = field(default_factory=lambda: _int("TILE_PAD", 10))
    # How many enhancements may run at once. CPU inference is heavy, so keep
    # this at 1 unless the host has spare cores and memory.
    max_concurrent_jobs: int = field(
        default_factory=lambda: max(1, _int("MAX_CONCURRENT_JOBS", 1))
    )
    # Torch intra-op threads. 0 lets torch decide.
    torch_threads: int = field(default_factory=lambda: _int("TORCH_THREADS", 0))


def get_settings() -> Settings:
    return Settings()
