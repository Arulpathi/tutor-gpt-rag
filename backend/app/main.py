"""FastAPI application factory with early multipart size guard and lifespan cleanup."""

import asyncio
import logging
import time
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager, suppress
from uuid import uuid4

import anyio
from fastapi import FastAPI, Request, Response, status
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from sqlalchemy.exc import OperationalError, ProgrammingError
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from backend.app.api.routes import documents, health, sessions
from backend.app.core.config import Settings, get_settings
from backend.app.core.errors import register_exception_handlers
from backend.app.core.logging import configure_logging, redact_sensitive_text, request_id_ctx
from backend.app.core.rate_limit import SlidingWindowRateLimiter
from backend.app.core.security import purge_expired_sessions, recover_stale_documents
from backend.app.ingestion.pdf_parser import ParsedPdfResult, parse_pdf_isolated
from backend.app.schemas.errors import ErrorResponse
from backend.app.storage.database import build_db_engine, build_session_factory

logger = logging.getLogger(__name__)
PdfParserCallable = Callable[..., Awaitable[ParsedPdfResult]]


class _RequestBodyTooLargeError(Exception):
    """Internal control-flow exception raised when streaming request body exceeds limit."""


class UploadRequestSizeLimitMiddleware:
    """ASGI guard rejecting oversized multipart uploads before python-multipart buffers them."""

    def __init__(self, app: ASGIApp, *, max_request_bytes: int) -> None:
        self.app = app
        self.max_request_bytes = max_request_bytes

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        method = scope.get("method", "").upper()
        path = scope.get("path", "")
        if method != "POST" or path != "/api/v1/documents":
            await self.app(scope, receive, send)
            return

        req_id = uuid4().hex
        scope.setdefault("state", {})["request_id"] = req_id

        for raw_name, raw_val in scope.get("headers", ()):
            if raw_name.lower() == b"content-length":
                try:
                    content_length = int(raw_val.decode("ascii"))
                except (UnicodeDecodeError, ValueError):
                    content_length = -1
                if content_length > self.max_request_bytes:
                    await self._send_413(scope, receive, send, req_id)
                    return

        received_bytes = 0

        async def bounded_receive() -> Message:
            nonlocal received_bytes
            message = await receive()
            if message["type"] == "http.request":
                received_bytes += len(message.get("body", b""))
                if received_bytes > self.max_request_bytes:
                    raise _RequestBodyTooLargeError()
            return message

        try:
            await self.app(scope, bounded_receive, send)
        except _RequestBodyTooLargeError:
            await self._send_413(scope, receive, send, req_id)

    async def _send_413(self, scope: Scope, receive: Receive, send: Send, req_id: str) -> None:
        response = JSONResponse(
            status_code=status.HTTP_413_CONTENT_TOO_LARGE,
            content=ErrorResponse(
                error_code="PAYLOAD_TOO_LARGE",
                message=(
                    "Multipart request exceeds maximum allowed size of "
                    f"{self.max_request_bytes} bytes."
                ),
                request_id=req_id,
            ).model_dump(),
            headers={"X-Request-ID": req_id},
        )
        await response(scope, receive, send)


def _run_maintenance_cycle(session_factory, stale_after_seconds: int) -> None:
    try:
        with session_factory() as db:
            recover_stale_documents(db, stale_after_seconds=stale_after_seconds)
            purge_expired_sessions(db)
    except (OperationalError, ProgrammingError):
        # Schema may not be migrated yet in standalone/health-only runs.
        logger.debug("Skipping startup/periodic DB maintenance before schema initialization")


def create_app(
    settings: Settings | None = None,
    *,
    db_probe: health.DatabaseProbeCallable | None = None,
    qdrant_probe: health.QdrantProbeCallable | None = None,
    pdf_parser: PdfParserCallable | None = None,
) -> FastAPI:
    """Create and configure the FastAPI application without side-effect downloads."""
    resolved_settings = settings or get_settings()
    configure_logging(resolved_settings.log_level)

    db_engine = build_db_engine(resolved_settings)
    db_session_factory = build_session_factory(db_engine)

    @asynccontextmanager
    async def lifespan(app_instance: FastAPI) -> AsyncIterator[None]:
        await anyio.to_thread.run_sync(
            _run_maintenance_cycle,
            db_session_factory,
            resolved_settings.stale_processing_timeout_seconds,
        )

        async def _periodic_cleanup() -> None:
            while True:
                await asyncio.sleep(resolved_settings.session_cleanup_interval_seconds)
                await anyio.to_thread.run_sync(
                    _run_maintenance_cycle,
                    db_session_factory,
                    resolved_settings.stale_processing_timeout_seconds,
                )

        cleanup_task = asyncio.create_task(_periodic_cleanup())
        try:
            yield
        finally:
            cleanup_task.cancel()
            with suppress(asyncio.CancelledError):
                await cleanup_task
            engine = getattr(app_instance.state, "db_engine", None)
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
    application.state.db_engine = db_engine
    application.state.db_session_factory = db_session_factory
    application.state.rate_limiter = SlidingWindowRateLimiter()
    application.state.ingestion_semaphore = asyncio.Semaphore(
        resolved_settings.max_concurrent_ingestions
    )
    application.state.pdf_parser = pdf_parser or parse_pdf_isolated

    allow_credentials = "*" not in resolved_settings.allowed_origins
    application.add_middleware(
        CORSMiddleware,
        allow_origins=resolved_settings.allowed_origins,
        allow_credentials=allow_credentials,
        allow_methods=["GET", "POST", "DELETE", "OPTIONS"],
        allow_headers=["Content-Type", "Authorization", "X-CSRF-Token"],
    )

    @application.middleware("http")
    async def request_context_middleware(request: Request, call_next) -> Response:
        existing_id = getattr(request.state, "request_id", None)
        req_id = existing_id if isinstance(existing_id, str) and existing_id else uuid4().hex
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

    max_request_bytes = (
        resolved_settings.max_upload_bytes + resolved_settings.max_multipart_overhead_bytes
    )
    application.add_middleware(
        UploadRequestSizeLimitMiddleware,
        max_request_bytes=max_request_bytes,
    )

    register_exception_handlers(application)
    application.include_router(health.router)
    application.include_router(sessions.router)
    application.include_router(documents.router)
    return application


app = create_app()
