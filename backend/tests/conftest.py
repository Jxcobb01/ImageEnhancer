import io
import os
from dataclasses import replace
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from PIL import Image

from app.config import Settings
from app.main import create_app

WEIGHTS_DIR = Path(os.getenv("MODEL_DIR", Path(__file__).resolve().parent.parent / "weights"))


class FakeEnhancer:
    """Stands in for the model in endpoint tests: plain bicubic 4x."""

    scale = 4

    def __init__(self):
        self.calls = 0

    def enhance(self, image):
        self.calls += 1
        image = image.convert("RGBA" if "A" in image.getbands() else "RGB")
        return image.resize((image.width * 4, image.height * 4), Image.Resampling.BICUBIC)


def make_image_bytes(size=(32, 24), fmt="PNG", mode="RGB", color=(200, 30, 60)):
    img = Image.new(mode, size, color)
    buf = io.BytesIO()
    img.save(buf, format=fmt)
    return buf.getvalue()


@pytest.fixture
def settings():
    return replace(
        Settings(),
        cors_origins=["http://localhost:3000", "https://example.app"],
        max_upload_bytes=1 * 1024 * 1024,
        max_input_side=512,
        max_input_pixels=200_000,
    )


@pytest.fixture
def fake_enhancer():
    return FakeEnhancer()


@pytest.fixture
def client(settings, fake_enhancer):
    with TestClient(create_app(settings, enhancer=fake_enhancer)) as c:
        yield c
