"""FastAPI application factory for TutorGPT."""

import logging
import time
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from uuid import uuid4

from fastapi import FastAPI, Request, Response
from fastapi.middleware.cors import CORSMiddleware
from sqlalchemy.engine import Engine

from backend.app.api.routes import health
from backend.app.core.config import Settings, get_settings
from backend.app.core.errors import register_exception_handlers
from backend.app.core.logging import configure_logging, redact_sensitive_text, request_id_ctx

logger = logging.getLogger(__name__)


def create_app(
    settings: Settings | None = None,
    *,
    db_probe: health.DatabaseProbeCallable | None = None,
    qdrant_probe: health.QdrantProbeCallable | None = None,
) -> FastAPI:
    """Create and configure the FastAPI application without side-effect downloads."""
    resolved_settings = settings or get_settings()
    configure_logging(resolved_settings.log_level)

    @asynccontextmanager
    async def lifespan(app_instance: FastAPI) -> AsyncIterator[None]:
        engine: Engine | None = None
        if resolved_settings.readiness_check_db and db_probe is None:
            engine = health.build_db_engine(resolved_settings)
        app_instance.state.db_engine = engine
        try:
            yield
        finally:
            if engine is not None:
                engine.dispose()

    application = FastAPI(
        title=resolved_settings.app_name,
        version=resolved_settings.app_version,
        description="Citation-grounded AI document intelligence backend.",
        lifespan=lifespan,
    )
    application.state.settings = resolved_settings
    application.state.db_probe = db_probe or health.check_database_readiness
    application.state.qdrant_probe = qdrant_probe or health.check_qdrant_readiness
    application.state.db_engine = None

    allow_credentials = "*" not in resolved_settings.allowed_origins
    application.add_middleware(
        CORSMiddleware,
        allow_origins=resolved_settings.allowed_origins,
        allow_credentials=allow_credentials,
        allow_methods=["GET", "POST", "DELETE", "OPTIONS"],
        allow_headers=["Content-Type", "X-Request-ID"],
    )

    @application.middleware("http")
    async def request_context_middleware(request: Request, call_next) -> Response:
        req_id = uuid4().hex
        request.state.request_id = req_id
        token = request_id_ctx.set(req_id)
        started = time.perf_counter()
        status_code = 500
        try:
            response = await call_next(request)
            status_code = response.status_code
            response.headers["X-Request-ID"] = req_id
            return response
        finally:
            duration_ms = round((time.perf_counter() - started) * 1000, 2)
            safe_path = redact_sensitive_text(request.url.path)
            logger.info(
                "HTTP request method=%s path=%s status=%s duration_ms=%s",
                request.method,
                safe_path,
                status_code,
                duration_ms,
            )
            request_id_ctx.reset(token)

    register_exception_handlers(application)
    application.include_router(health.router)
    return application


app = create_app()
