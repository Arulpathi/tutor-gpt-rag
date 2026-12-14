"""FastAPI application factory for TutorGPT."""

import logging
import re
import time
from uuid import uuid4

from fastapi import FastAPI, Request, Response
from fastapi.middleware.cors import CORSMiddleware

from backend.app.api.routes import health
from backend.app.core.config import Settings, get_settings
from backend.app.core.errors import register_exception_handlers
from backend.app.core.logging import configure_logging, request_id_ctx

logger = logging.getLogger(__name__)
_REQUEST_ID_RE = re.compile(r"^[A-Za-z0-9._\-]{8,64}$")


def _resolve_request_id(header_value: str | None) -> str:
    if header_value and _REQUEST_ID_RE.match(header_value.strip()):
        return header_value.strip()
    return uuid4().hex


def create_app(
    settings: Settings | None = None,
    *,
    db_probe: health.ProbeCallable | None = None,
    qdrant_probe: health.ProbeCallable | None = None,
) -> FastAPI:
    """Create and configure the FastAPI application without side-effect downloads."""
    resolved_settings = settings or get_settings()
    configure_logging(resolved_settings.log_level)

    application = FastAPI(
        title=resolved_settings.app_name,
        version=resolved_settings.app_version,
        description="Citation-grounded AI document intelligence backend.",
    )
    application.state.settings = resolved_settings
    application.state.db_probe = db_probe or health.check_database_readiness
    application.state.qdrant_probe = qdrant_probe or health.check_qdrant_readiness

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
        req_id = _resolve_request_id(request.headers.get("X-Request-ID"))
        token = request_id_ctx.set(req_id)
        started = time.perf_counter()
        try:
            response = await call_next(request)
        finally:
            duration_ms = round((time.perf_counter() - started) * 1000, 2)
            logger.info(
                "HTTP request method=%s path=%s duration_ms=%s",
                request.method,
                request.url.path,
                duration_ms,
            )
            request_id_ctx.reset(token)
        response.headers["X-Request-ID"] = req_id
        return response

    register_exception_handlers(application)
    application.include_router(health.router)
    return application


app = create_app()
