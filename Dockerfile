FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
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
    && pip install --no-cache-dir -r requirements.txt

COPY backend ./backend

# Ensure cache directories remain writable if a managed Docker runtime launches with an arbitrary UID
RUN chown -R appuser:appgroup /app /home/appuser \
    && chmod -R 775 /app/.cache /home/appuser/.cache

USER appuser

ENV PORT=8000
EXPOSE 8000 7860

HEALTHCHECK --interval=30s --timeout=5s --start-period=15s --retries=3 \
    CMD python -c "import os, urllib.request; port = os.environ.get('PORT', '8000'); urllib.request.urlopen(f'http://127.0.0.1:{port}/health', timeout=3)" || exit 1

CMD ["sh", "-c", "uvicorn backend.app.main:app --host 0.0.0.0 --port ${PORT:-8000} --workers 1 --no-access-log"]
