"""Server-side checks on uploaded images.

Everything here raises `InvalidImageError` (mapped to HTTP 400) or
`UploadTooLargeError` (HTTP 413) so a bad upload never becomes a 500.
"""

from __future__ import annotations

import io
import warnings

from fastapi import UploadFile
from PIL import Image, UnidentifiedImageError

from .config import Settings

# Formats we accept, as reported by Pillow after sniffing the file's bytes
# (the client-supplied filename and content type are not trusted).
ALLOWED_FORMATS = {"JPEG", "PNG", "WEBP"}
READ_CHUNK = 1024 * 1024


class InvalidImageError(ValueError):
    pass


class UploadTooLargeError(ValueError):
    pass


async def read_upload(file: UploadFile, max_bytes: int) -> bytes:
    """Read the upload in chunks, stopping as soon as it exceeds max_bytes."""
    buf = bytearray()
    while True:
        chunk = await file.read(READ_CHUNK)
        if not chunk:
            break
        buf.extend(chunk)
        if len(buf) > max_bytes:
            limit_mb = max_bytes / (1024 * 1024)
            raise UploadTooLargeError(f"File is larger than the {limit_mb:g} MB limit.")
    if not buf:
        raise InvalidImageError("The uploaded file is empty.")
    return bytes(buf)


def load_image(data: bytes, settings: Settings) -> Image.Image:
    """Decode and validate image bytes. Returns a fully loaded PIL image."""
    try:
        with warnings.catch_warnings():
            # Pillow warns (then errors) on decompression bombs; make both errors.
            warnings.simplefilter("error", Image.DecompressionBombWarning)
            probe = Image.open(io.BytesIO(data))
            fmt = probe.format
            width, height = probe.size
            probe.verify()  # structural check without decoding pixels
    except (UnidentifiedImageError, Image.DecompressionBombWarning, Image.DecompressionBombError):
        raise InvalidImageError("The file is not a supported image.") from None
    except Exception:
        raise InvalidImageError("The image file is corrupted or unreadable.") from None

    if fmt not in ALLOWED_FORMATS:
        allowed = ", ".join(sorted(ALLOWED_FORMATS))
        raise InvalidImageError(f"Unsupported image format {fmt}. Allowed: {allowed}.")

    if width < 1 or height < 1:
        raise InvalidImageError("The image has no pixels.")
    if max(width, height) > settings.max_input_side:
        raise InvalidImageError(
            f"Image is {width}x{height}; the longest side may be at most "
            f"{settings.max_input_side} px."
        )
    if width * height > settings.max_input_pixels:
        raise InvalidImageError(
            f"Image is {width}x{height} ({width * height} px); the limit is "
            f"{settings.max_input_pixels} px."
        )

    # verify() leaves the image unusable, so decode again for real.
    try:
        image = Image.open(io.BytesIO(data))
        image.load()
    except Exception:
        raise InvalidImageError("The image file is corrupted or unreadable.") from None

    # Respect camera orientation so phone photos are not sideways.
    try:
        from PIL import ImageOps

        image = ImageOps.exif_transpose(image)
    except Exception:  # pragma: no cover - bad EXIF should not fail the request
        pass
    return image
