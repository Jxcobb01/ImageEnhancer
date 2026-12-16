"""Loads a pretrained Real-ESRGAN model and runs tiled inference on PIL images."""

from __future__ import annotations

import hashlib
import logging
import math
from pathlib import Path
from typing import Protocol

import numpy as np
import torch
from PIL import Image

from .config import Settings
from .models import ModelSpec, get_spec

logger = logging.getLogger(__name__)


class ImageEnhancer(Protocol):
    scale: int

    @torch.inference_mode()
    def enhance(self, image: Image.Image) -> Image.Image: ...


class WeightsNotFoundError(RuntimeError):
    pass


def sha256_of(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _pick_device(requested: str) -> torch.device:
    requested = requested.lower()
    if requested == "auto":
        return torch.device("cuda" if torch.cuda.is_available() else "cpu")
    if requested == "cuda" and not torch.cuda.is_available():
        logger.warning("DEVICE=cuda requested but CUDA is unavailable; using CPU")
        return torch.device("cpu")
    return torch.device(requested)


class RealESRGANEnhancer:
    """Real-ESRGAN x4 upscaler.

    The image is split into overlapping tiles so memory stays bounded no matter
    how large the input is; each tile is padded, upscaled, and the padding is
    cropped away before pasting, which hides seams.
    """

    def __init__(self, settings: Settings, verify_checksum: bool = True) -> None:
        self.settings = settings
        self.spec: ModelSpec = get_spec(settings.model_name)
        self.scale = self.spec.scale
        self.device = _pick_device(settings.device)
        if settings.torch_threads:
            torch.set_num_threads(settings.torch_threads)

        weights_path = settings.model_dir / self.spec.filename
        if not weights_path.is_file():
            raise WeightsNotFoundError(
                f"Model weights not found at {weights_path}. "
                "Run `python scripts/download_weights.py` from backend/."
            )
        if verify_checksum:
            actual = sha256_of(weights_path)
            if actual != self.spec.sha256:
                raise WeightsNotFoundError(
                    f"Checksum mismatch for {weights_path}: expected {self.spec.sha256}, got {actual}. "
                    "Delete the file and download it again."
                )

        # weights_only=True refuses to unpickle arbitrary objects.
        checkpoint = torch.load(weights_path, map_location="cpu", weights_only=True)
        state = checkpoint.get("params_ema") or checkpoint.get("params") or checkpoint
        model = self.spec.build()
        model.load_state_dict(state, strict=True)
        self.model = model.eval().to(self.device)
        logger.info("Loaded %s on %s", self.spec.name, self.device)

    @torch.inference_mode()
    def _upscale_tensor(self, img: torch.Tensor) -> torch.Tensor:
        """img: (1, 3, H, W) float in [0, 1]. Returns (1, 3, H*s, W*s)."""
        tile = self.settings.tile_size
        if tile <= 0:
            return self.model(img)

        _, channels, height, width = img.shape
        scale = self.scale
        pad = self.settings.tile_pad
        output = img.new_zeros((1, channels, height * scale, width * scale))
        tiles_x = math.ceil(width / tile)
        tiles_y = math.ceil(height / tile)

        for ty in range(tiles_y):
            for tx in range(tiles_x):
                x0, y0 = tx * tile, ty * tile
                x1, y1 = min(x0 + tile, width), min(y0 + tile, height)
                px0, py0 = max(x0 - pad, 0), max(y0 - pad, 0)
                px1, py1 = min(x1 + pad, width), min(y1 + pad, height)

                out_tile = self.model(img[:, :, py0:py1, px0:px1])

                crop_x0 = (x0 - px0) * scale
                crop_y0 = (y0 - py0) * scale
                crop_x1 = crop_x0 + (x1 - x0) * scale
                crop_y1 = crop_y0 + (y1 - y0) * scale
                output[:, :, y0 * scale : y1 * scale, x0 * scale : x1 * scale] = out_tile[
                    :, :, crop_y0:crop_y1, crop_x0:crop_x1
                ]
        return output

    @torch.inference_mode()
    def enhance(self, image: Image.Image) -> Image.Image:
        """Upscale a PIL image 4x. Alpha (if any) is upscaled with bicubic."""
        alpha = None
        if image.mode in ("RGBA", "LA") or (image.mode == "P" and "transparency" in image.info):
            rgba = image.convert("RGBA")
            alpha = rgba.getchannel("A")
            rgb = rgba.convert("RGB")
        else:
            rgb = image.convert("RGB")

        arr = np.asarray(rgb, dtype=np.float32) / 255.0
        tensor = torch.from_numpy(arr).permute(2, 0, 1).unsqueeze(0).to(self.device)
        out = self._upscale_tensor(tensor).squeeze(0).clamp(0, 1)
        out_arr = (out.permute(1, 2, 0).cpu().numpy() * 255.0).round().astype(np.uint8)
        result = Image.fromarray(out_arr, mode="RGB")

        if alpha is not None:
            alpha_up = alpha.resize(result.size, Image.Resampling.BICUBIC)
            result.putalpha(alpha_up)
        return result
