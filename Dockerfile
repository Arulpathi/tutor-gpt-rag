FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    MALLOC_ARENA_MAX=2 \
    OMP_NUM_THREADS=1 \
    HOME=/home/appuser \
    HF_HOME=/app/.cache/hf \
    FASTEMBED_CACHE_PATH=/app/.cache/fastembed \
    EMBEDDING_CACHE_DIR=/app/.cache/fastembed

WORKDIR /app

# Use explicit UID/GID 1000 cleanly (compatible with Hugging Face Spaces Docker runtime & standard rootless hosts)
RUN groupadd --gid 1000 appgroup \
    && useradd --uid 1000 --gid appgroup --create-home --home-dir /home/appuser --shell /usr/sbin/nologin appuser \
    && mkdir -p /home/appuser/.cache /app/.cache/hf /app/.cache/fastembed

COPY requirements.txt pyproject.toml alembic.ini ./
RUN python -m pip install --no-cache-dir --upgrade pip \
    && pip install --no-cache-dir -r requirements.txt \
    && python -c "from huggingface_hub import snapshot_download; snapshot_download(repo_id='Qdrant/bge-small-en-v1.5-onnx-Q', revision='aa8f8b060edb00e03bfdd08813a2949946c8ba55', cache_dir='/app/.cache/fastembed', token=False)"

COPY backend ./backend

# Ensure cache directories remain writable if a managed Docker runtime launches with an arbitrary UID
RUN chown -R appuser:appgroup /app /home/appuser \
    && chmod -R 775 /app/.cache /home/appuser/.cache

USER appuser

ENV PORT=8000
EXPOSE 8000 7860

# External hosts (Render `healthCheckPath: /health`, Docker Compose `healthcheck:`) probe `/health`/`/ready`
# without spawning periodic extra `python` subprocesses inside constrained `512 MB` / `0.1 CPU` containers.
CMD ["sh", "-c", "uvicorn backend.app.main:app --host 0.0.0.0 --port ${PORT:-8000} --workers 1 --no-access-log"]
