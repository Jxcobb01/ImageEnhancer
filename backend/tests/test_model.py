"""Runs the real pretrained Real-ESRGAN weights. Skipped if they are not downloaded."""

import io
from dataclasses import replace

import numpy as np
import pytest
from PIL import Image, ImageDraw

torch = pytest.importorskip("torch")

from app.config import Settings  # noqa: E402
from app.models import MODELS  # noqa: E402

from .conftest import WEIGHTS_DIR  # noqa: E402


def _test_image(size=(48, 40)):
    img = Image.new("RGB", size, (240, 240, 235))
    draw = ImageDraw.Draw(img)
    draw.rectangle((6, 6, 22, 30), fill=(200, 30, 40))
    draw.ellipse((24, 8, 44, 34), fill=(30, 90, 200))
    draw.line((0, 38, 47, 2), fill=(10, 10, 10), width=2)
    return img


def _settings(name, **kw):
    return replace(Settings(), model_name=name, model_dir=WEIGHTS_DIR, device="cpu", **kw)


@pytest.mark.parametrize("name", sorted(MODELS))
def test_real_model_upscales_4x_in_color(name):
    spec = MODELS[name]
    if not (WEIGHTS_DIR / spec.filename).is_file():
        pytest.skip(f"{spec.filename} not downloaded")
    from app.enhancer import RealESRGANEnhancer

    enhancer = RealESRGANEnhancer(_settings(name, tile_size=0))
    src = _test_image()
    out = enhancer.enhance(src)
    assert out.size == (src.width * 4, src.height * 4)
    assert out.mode == "RGB"

    arr = np.asarray(out, dtype=np.int16)
    # Still in color (grayscale would have R == G == B everywhere).
    assert np.abs(arr[..., 0] - arr[..., 2]).max() > 100
    # Close to the source when shrunk back down: the model enhances, it does not invent.
    back = np.asarray(out.resize(src.size, Image.Resampling.BICUBIC), dtype=np.int16)
    assert np.abs(back - np.asarray(src, dtype=np.int16)).mean() < 12
    # Different from a plain bicubic upscale.
    bicubic = np.asarray(src.resize(out.size, Image.Resampling.BICUBIC), dtype=np.int16)
    assert np.abs(arr - bicubic).mean() > 1


def test_tiling_matches_whole_image():
    name = "realesr-general-x4v3"
    if not (WEIGHTS_DIR / MODELS[name].filename).is_file():
        pytest.skip("weights not downloaded")
    from app.enhancer import RealESRGANEnhancer

    src = _test_image((70, 50))
    whole = np.asarray(RealESRGANEnhancer(_settings(name, tile_size=0)).enhance(src), dtype=np.int16)
    tiled = np.asarray(
        RealESRGANEnhancer(_settings(name, tile_size=32, tile_pad=10)).enhance(src), dtype=np.int16
    )
    assert whole.shape == tiled.shape
    assert np.abs(whole - tiled).mean() < 1.0


def test_end_to_end_with_real_model():
    name = "realesr-general-x4v3"
    if not (WEIGHTS_DIR / MODELS[name].filename).is_file():
        pytest.skip("weights not downloaded")
    from fastapi.testclient import TestClient

    from app.main import create_app

    buf = io.BytesIO()
    _test_image().save(buf, format="JPEG", quality=70)
    with TestClient(create_app(_settings(name))) as client:
        assert client.get("/health").json()["model"] == name
        resp = client.post("/api/enhance", files={"file": ("t.jpg", buf.getvalue(), "image/jpeg")})
    assert resp.status_code == 200
    assert Image.open(io.BytesIO(resp.content)).size == (192, 160)


def test_bad_checksum_is_refused(tmp_path):
    from app.enhancer import RealESRGANEnhancer, WeightsNotFoundError

    (tmp_path / MODELS["realesr-general-x4v3"].filename).write_bytes(b"not weights")
    with pytest.raises(WeightsNotFoundError, match="Checksum mismatch"):
        RealESRGANEnhancer(replace(Settings(), model_dir=tmp_path))
