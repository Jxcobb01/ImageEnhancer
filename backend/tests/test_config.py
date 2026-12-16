import pytest

from app.config import Settings


def test_defaults(monkeypatch):
    for var in ("CORS_ORIGINS", "MODEL_NAME", "MAX_UPLOAD_MB", "MAX_INPUT_SIDE"):
        monkeypatch.delenv(var, raising=False)
    s = Settings()
    assert s.cors_origins == ["http://localhost:3000"]
    assert s.model_name == "realesr-general-x4v3"
    assert s.max_upload_bytes == 10 * 1024 * 1024
    assert s.max_input_side == 1024


def test_env_overrides(monkeypatch):
    monkeypatch.setenv("CORS_ORIGINS", "https://a.example/, https://b.example")
    monkeypatch.setenv("MAX_UPLOAD_MB", "5")
    s = Settings()
    assert s.cors_origins == ["https://a.example", "https://b.example"]
    assert s.max_upload_bytes == 5 * 1024 * 1024


def test_bad_int_raises(monkeypatch):
    monkeypatch.setenv("MAX_UPLOAD_MB", "lots")
    with pytest.raises(ValueError, match="MAX_UPLOAD_MB"):
        Settings()
