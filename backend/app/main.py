"""FastAPI application factory with early multipart size guard and lifespan cleanup."""

import asyncio
import logging
import secrets
import time
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager, suppress
from functools import partial
from uuid import uuid4

import anyio
from fastapi import FastAPI, Request, Response, status
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from sqlalchemy.exc import OperationalError, ProgrammingError
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from backend.app.api.routes import conversations, documents, health, retrieval, sessions
from backend.app.core.config import Settings, get_settings
from backend.app.core.errors import register_exception_handlers
from backend.app.core.logging import configure_logging, redact_sensitive_text, request_id_ctx
from backend.app.core.rate_limit import SlidingWindowRateLimiter
from backend.app.core.security import purge_expired_sessions, recover_stale_documents
from backend.app.ingestion.pdf_parser import ParsedPdfResult, parse_pdf_isolated
from backend.app.providers.embeddings import EmbeddingProvider, build_embedding_provider
from backend.app.providers.llm import LLMProvider, build_llm_provider
from backend.app.rag.bm25 import SessionBM25Cache
from backend.app.rag.chat_service import ConversationTurnGuard
from backend.app.schemas.errors import ErrorResponse
from backend.app.storage.database import build_db_engine, build_session_factory
from backend.app.storage.outbox import process_vector_cleanup_outbox
from backend.app.storage.vector_store import VectorStore, build_vector_store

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


def _run_maintenance_cycle(
    session_factory,
    vector_store: VectorStore,
    bm25_cache: SessionBM25Cache,
    *,
    stale_after_seconds: int,
    collection_name: str,
) -> None:
    try:
        with session_factory() as db:
            recover_stale_documents(
                db,
                stale_after_seconds=stale_after_seconds,
                collection_name=collection_name,
            )
            purge_expired_sessions(
                db,
                collection_name=collection_name,
                bm25_cache=bm25_cache,
            )
        process_vector_cleanup_outbox(session_factory, vector_store)
    except (OperationalError, ProgrammingError):
        # Schema may not be migrated yet in standalone/health-only runs.
        logger.debug("Skipping startup/periodic DB maintenance before schema initialization")


def create_app(
    settings: Settings | None = None,
    *,
    db_probe: health.DatabaseProbeCallable | None = None,
    qdrant_probe: health.QdrantProbeCallable | None = None,
    pgvector_probe: health.DatabaseProbeCallable | None = None,
    pdf_parser: PdfParserCallable | None = None,
    embedding_provider: EmbeddingProvider | None = None,
    vector_store: VectorStore | None = None,
    llm_provider: LLMProvider | None = None,
) -> FastAPI:
    """Create and configure the FastAPI application without side-effect downloads."""
    resolved_settings = settings or get_settings()
    configure_logging(resolved_settings.log_level)

    db_engine = build_db_engine(resolved_settings)
    db_session_factory = build_session_factory(db_engine)
    resolved_embedder = embedding_provider or build_embedding_provider(resolved_settings)
    resolved_vector_store = vector_store or build_vector_store(
        resolved_settings,
        db_engine=db_engine,
        session_factory=db_session_factory,
    )
    resolved_llm_provider = llm_provider or build_llm_provider(resolved_settings)
    bm25_cache = SessionBM25Cache(
        max_cached_sessions=resolved_settings.bm25_max_cached_sessions,
        max_chunks_per_session=resolved_settings.bm25_max_chunks_per_session,
    )

    @asynccontextmanager
    async def lifespan(app_instance: FastAPI) -> AsyncIterator[None]:
        await anyio.to_thread.run_sync(
            partial(
                _run_maintenance_cycle,
                db_session_factory,
                resolved_vector_store,
                bm25_cache,
                stale_after_seconds=resolved_settings.stale_processing_timeout_seconds,
                collection_name=resolved_settings.vector_collection_name,
            )
        )

        async def _periodic_cleanup() -> None:
            while True:
                await asyncio.sleep(resolved_settings.session_cleanup_interval_seconds)
                await anyio.to_thread.run_sync(
                    partial(
                        _run_maintenance_cycle,
                        db_session_factory,
                        resolved_vector_store,
                        bm25_cache,
                        stale_after_seconds=resolved_settings.stale_processing_timeout_seconds,
                        collection_name=resolved_settings.vector_collection_name,
                    )
                )

        cleanup_task = asyncio.create_task(_periodic_cleanup())
        try:
            yield
        finally:
            cleanup_task.cancel()
            with suppress(asyncio.CancelledError):
                await cleanup_task
            resolved_llm_provider.close()
            resolved_vector_store.close()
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
    application.state.pgvector_probe = pgvector_probe or health.check_pgvector_readiness
    application.state.db_engine = db_engine
    application.state.db_session_factory = db_session_factory
    application.state.rate_limiter = SlidingWindowRateLimiter()
    application.state.ingestion_semaphore = asyncio.Semaphore(
        resolved_settings.max_concurrent_ingestions
    )
    application.state.indexing_semaphore = asyncio.Semaphore(
        resolved_settings.max_concurrent_indexing
    )
    application.state.llm_semaphore = asyncio.Semaphore(
        resolved_settings.llm_max_concurrent_requests
    )
    # A 1/1 worker profile is used by the memory-constrained public deployment.
    # Serialize heavy document processing and query inference across request types,
    # not just within each endpoint, without reducing local/CI default concurrency.
    application.state.retrieval_semaphore = None
    if (
        resolved_settings.max_concurrent_ingestions == 1
        and resolved_settings.max_concurrent_indexing == 1
    ):
        heavy_work_slot = application.state.ingestion_semaphore
        application.state.indexing_semaphore = heavy_work_slot
        application.state.llm_semaphore = heavy_work_slot
        application.state.retrieval_semaphore = heavy_work_slot
    application.state.pdf_parser = pdf_parser or parse_pdf_isolated
    application.state.embedding_provider = resolved_embedder
    application.state.vector_store = resolved_vector_store
    application.state.llm_provider = resolved_llm_provider
    application.state.bm25_cache = bm25_cache
    application.state.conversation_turn_guard = ConversationTurnGuard()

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
            proxy_secret = resolved_settings.proxy_shared_secret
            if (
                proxy_secret is not None
                and request.url.path.startswith("/api/v1")
                and request.method != "OPTIONS"
            ):
                supplied = request.headers.get("x-tutorgpt-proxy-secret", "")
                if not secrets.compare_digest(supplied, proxy_secret.get_secret_value()):
                    status_code = status.HTTP_403_FORBIDDEN
                    response = JSONResponse(
                        status_code=status.HTTP_403_FORBIDDEN,
                        content=ErrorResponse(
                            error_code="FORBIDDEN_DIRECT_ACCESS",
                            message="Direct unauthenticated API access is disabled.",
                            request_id=req_id,
                        ).model_dump(),
                    )
                    response.headers["X-Request-ID"] = req_id
                    return response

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
    application.include_router(retrieval.router)
    application.include_router(conversations.router)
    return application


app = create_app()
