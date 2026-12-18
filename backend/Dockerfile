# CPU image for the AI Image Enhancer API (FastAPI + Real-ESRGAN).
# Build from backend/:   docker build -t image-enhancer-api .
# Run:                   docker run -p 8080:8080 -e CORS_ORIGINS=http://localhost:3000 image-enhancer-api

FROM python:3.12-slim AS base

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1

WORKDIR /app

# CPU-only PyTorch wheels keep the image far smaller than the default CUDA build.
# Override with --build-arg TORCH_INDEX_URL=https://pypi.org/simple if the
# PyTorch index is unreachable from your build machine.
ARG TORCH_INDEX_URL=https://download.pytorch.org/whl/cpu
COPY requirements.txt .
RUN pip install torch==2.15.0 --index-url ${TORCH_INDEX_URL} \
 && pip install -r requirements.txt

# Bake the pretrained weights into the image (checksum-verified) so containers
# start without network access. Add --build-arg MODELS=--all for both models.
ARG MODELS=""
ENV MODEL_DIR=/app/weights
COPY scripts/ scripts/
RUN python scripts/download_weights.py ${MODELS}

COPY app/ app/

# AWS Lambda Web Adapter: lets this same image run as a Lambda function (it
# forwards Lambda invocations to uvicorn). It only starts inside Lambda, so the
# image behaves exactly the same under Docker, ECS or locally.
COPY --from=public.ecr.aws/awsguru/aws-lambda-adapter:1.1.0 /lambda-adapter /opt/extensions/lambda-adapter

RUN useradd --create-home --uid 10001 appuser && chown -R appuser /app
USER appuser

ENV PORT=8080
EXPOSE 8080

HEALTHCHECK --interval=30s --timeout=5s --start-period=60s --retries=3 \
  CMD python -c "import os,urllib.request; urllib.request.urlopen(f'http://127.0.0.1:{os.environ.get(\"PORT\",\"8080\")}/health', timeout=4)" || exit 1

# One worker: the model is held in memory per worker, and MAX_CONCURRENT_JOBS
# controls how many enhancements run at once inside it.
CMD ["sh", "-c", "exec uvicorn app.main:app --host 0.0.0.0 --port ${PORT} --workers 1 --timeout-keep-alive 75"]
