"""Endpoint tests with a fake enhancer: contract, input safety, CORS."""

import io

from PIL import Image

from .conftest import make_image_bytes


def post_file(client, data, name="photo.png", content_type="image/png"):
    return client.post("/api/enhance", files={"file": (name, data, content_type)})


def test_root(client):
    assert client.get("/").json() == {"message": "AI Image Enhancer API"}


def test_health_ok(client):
    body = client.get("/health").json()
    assert body["status"] == "ok"
    assert body["scale"] == 4


def test_enhance_png_returns_4x_png(client, fake_enhancer):
    resp = post_file(client, make_image_bytes((32, 24)))
    assert resp.status_code == 200
    assert resp.headers["content-type"] == "image/png"
    out = Image.open(io.BytesIO(resp.content))
    assert out.format == "PNG"
    assert out.size == (128, 96)
    assert fake_enhancer.calls == 1


def test_enhance_keeps_color(client):
    resp = post_file(client, make_image_bytes((16, 16), color=(200, 30, 60)))
    r, g, b = Image.open(io.BytesIO(resp.content)).convert("RGB").getpixel((30, 30))
    assert r > 150 and g < 80 and b < 100  # not grayscale


def test_enhance_jpeg_and_webp(client):
    for fmt, ctype in (("JPEG", "image/jpeg"), ("WEBP", "image/webp")):
        resp = post_file(client, make_image_bytes((20, 20), fmt=fmt), name=f"x.{fmt.lower()}", content_type=ctype)
        assert resp.status_code == 200, (fmt, resp.text)
        assert Image.open(io.BytesIO(resp.content)).size == (80, 80)


def test_enhance_keeps_alpha(client):
    resp = post_file(client, make_image_bytes((10, 10), mode="RGBA", color=(0, 0, 255, 128)))
    out = Image.open(io.BytesIO(resp.content))
    assert out.mode == "RGBA"
    assert 100 < out.getpixel((20, 20))[3] < 160


def test_non_image_is_400(client):
    resp = post_file(client, b"this is not an image", name="notes.png")
    assert resp.status_code == 400
    assert "not a supported image" in resp.json()["detail"]


def test_truncated_image_is_400(client):
    data = make_image_bytes((64, 64), fmt="JPEG")
    resp = post_file(client, data[: len(data) // 2], name="cut.jpg", content_type="image/jpeg")
    assert resp.status_code == 400


def test_empty_file_is_400(client):
    resp = post_file(client, b"")
    assert resp.status_code == 400
    assert "empty" in resp.json()["detail"]


def test_disallowed_format_is_400(client):
    resp = post_file(client, make_image_bytes((8, 8), fmt="GIF"), name="a.gif", content_type="image/gif")
    assert resp.status_code == 400
    assert "Unsupported image format GIF" in resp.json()["detail"]


def test_lying_content_type_is_checked_by_bytes(client):
    # A GIF named .png with an image/png content type is still rejected.
    resp = post_file(client, make_image_bytes((8, 8), fmt="GIF"), name="a.png", content_type="image/png")
    assert resp.status_code == 400


def test_too_many_bytes_is_413(client):
    big = b"\x89PNG\r\n\x1a\n" + b"0" * (1024 * 1024 + 10)
    resp = post_file(client, big)
    assert resp.status_code == 413


def test_side_too_long_is_400(client):
    resp = post_file(client, make_image_bytes((600, 10)))
    assert resp.status_code == 400
    assert "longest side" in resp.json()["detail"]


def test_too_many_pixels_is_400(client):
    resp = post_file(client, make_image_bytes((500, 500)))
    assert resp.status_code == 400
    assert "limit" in resp.json()["detail"]


def test_missing_file_field_is_422(client):
    assert client.post("/api/enhance").status_code == 422


def test_cors_allows_configured_origin(client):
    resp = client.options(
        "/api/enhance",
        headers={"Origin": "https://example.app", "Access-Control-Request-Method": "POST"},
    )
    assert resp.headers.get("access-control-allow-origin") == "https://example.app"


def test_cors_blocks_other_origin(client):
    resp = client.options(
        "/api/enhance",
        headers={"Origin": "https://evil.example", "Access-Control-Request-Method": "POST"},
    )
    assert "access-control-allow-origin" not in resp.headers


def test_model_missing_gives_503(settings):
    from dataclasses import replace

    from fastapi.testclient import TestClient

    from app.main import create_app

    bad = replace(settings, model_dir=settings.model_dir / "does-not-exist")
    with TestClient(create_app(bad)) as c:
        assert c.get("/health").status_code == 503
        resp = c.post("/api/enhance", files={"file": ("a.png", make_image_bytes(), "image/png")})
        assert resp.status_code == 503
