"""FastAPI app: POST /api/enhance takes one image and returns a 4x-upscaled PNG."""

from __future__ import annotations

import asyncio
import io
import logging
from contextlib import asynccontextmanager

from fastapi import FastAPI, File, HTTPException, Request, UploadFile
from fastapi.concurrency import run_in_threadpool
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse, Response

from .config import Settings, get_settings
from .validation import InvalidImageError, UploadTooLargeError, load_image, read_upload

logger = logging.getLogger("image_enhancer")
logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")


def create_app(settings: Settings | None = None, enhancer=None) -> FastAPI:
    """Build the app. Tests pass a fake `enhancer`; production loads the model."""
    settings = settings or get_settings()

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        app.state.enhancer = enhancer
        app.state.model_error = None
        if app.state.enhancer is None:
            try:
                # Imported here so torch only loads when the real model is used.
                from .enhancer import RealESRGANEnhancer

                app.state.enhancer = await run_in_threadpool(RealESRGANEnhancer, settings)
            except Exception as exc:  # keep serving so /health can report it
                logger.exception("Model failed to load")
                app.state.model_error = str(exc)
        app.state.jobs = asyncio.Semaphore(settings.max_concurrent_jobs)
        yield

    app = FastAPI(title="AI Image Enhancer API", lifespan=lifespan)
    app.state.settings = settings

    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.cors_origins,
        allow_credentials=False,
        allow_methods=["GET", "POST", "OPTIONS"],
        allow_headers=["*"],
    )

    @app.exception_handler(InvalidImageError)
    async def _invalid_image(_: Request, exc: InvalidImageError):
        return JSONResponse(status_code=400, content={"detail": str(exc)})

    @app.exception_handler(UploadTooLargeError)
    async def _too_large(_: Request, exc: UploadTooLargeError):
        return JSONResponse(status_code=413, content={"detail": str(exc)})

    @app.get("/")
    async def read_root():
        return {"message": "AI Image Enhancer API"}

    @app.get("/health")
    async def health(request: Request):
        state = request.app.state
        if state.enhancer is None:
            return JSONResponse(
                status_code=503,
                content={"status": "error", "detail": state.model_error or "model not loaded"},
            )
        return {
            "status": "ok",
            "model": getattr(getattr(state.enhancer, "spec", None), "name", "custom"),
            "scale": state.enhancer.scale,
        }

    @app.post("/api/enhance")
    async def enhance_image(request: Request, file: UploadFile = File(...)):
        state = request.app.state
        if state.enhancer is None:
            raise HTTPException(status_code=503, detail="The enhancement model is not available.")

        data = await read_upload(file, settings.max_upload_bytes)

        def work() -> bytes:
            image = load_image(data, settings)
            enhanced = state.enhancer.enhance(image)
            buf = io.BytesIO()
            enhanced.save(buf, format="PNG", optimize=False)
            return buf.getvalue()

        async with state.jobs:
            try:
                png = await run_in_threadpool(work)
            except (InvalidImageError, UploadTooLargeError):
                raise
            except Exception:
                logger.exception("Enhancement failed")
                raise HTTPException(status_code=500, detail="Enhancement failed.") from None

        return Response(content=png, media_type="image/png")

    return app


app = create_app()
