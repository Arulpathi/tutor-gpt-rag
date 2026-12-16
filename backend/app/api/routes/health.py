"""Liveness and readiness endpoints with non-blocking dependency checks."""

import inspect
import logging
from collections.abc import Awaitable, Callable
from typing import Literal

import anyio
import httpx
from fastapi import APIRouter, Request, status
from fastapi.responses import JSONResponse
from sqlalchemy import text
from sqlalchemy.engine import Engine

from backend.app.core.config import Settings
from backend.app.schemas.health import HealthResponse, ReadinessCheck, ReadinessResponse
from backend.app.storage.database import build_db_engine

logger = logging.getLogger(__name__)
router = APIRouter(tags=["health"])

ProbeStatus = Literal["ok", "skipped", "unavailable"]
DatabaseProbeCallable = Callable[[Settings, Engine | None], ProbeStatus | Awaitable[ProbeStatus]]
QdrantProbeCallable = Callable[[Settings], ProbeStatus | Awaitable[ProbeStatus]]


def _check_database_sync(settings: Settings, engine: Engine | None) -> ProbeStatus:
    created_engine = False
    target_engine = engine
    try:
        if target_engine is None:
            target_engine = build_db_engine(settings)
            created_engine = True
        with target_engine.connect() as connection:
            connection.execute(text("SELECT 1"))
        return "ok"
    except Exception as exc:
        logger.warning("Database readiness check failed: %s", type(exc).__name__)
        return "unavailable"
    finally:
        if created_engine and target_engine is not None:
            target_engine.dispose()


def _check_pgvector_sync(settings: Settings, engine: Engine | None) -> ProbeStatus:
    created_engine = False
    target_engine = engine
    try:
        if settings.database_url.startswith("sqlite://"):
            return "unavailable"
        if target_engine is None:
            target_engine = build_db_engine(settings)
            created_engine = True
        with target_engine.connect() as connection:
            if connection.dialect.name != "postgresql":
                return "unavailable"
            has_ext = connection.execute(
                text("SELECT 1 FROM pg_extension WHERE extname = 'vector'")
            ).first()
            has_table = connection.execute(
                text("SELECT to_regclass('public.chunk_embeddings')")
            ).scalar()
        return "ok" if (has_ext is not None and has_table is not None) else "unavailable"
    except Exception as exc:
        logger.warning("pgvector readiness check failed: %s", type(exc).__name__)
        return "unavailable"
    finally:
        if created_engine and target_engine is not None:
            target_engine.dispose()


async def check_pgvector_readiness(
    settings: Settings,
    engine: Engine | None = None,
) -> ProbeStatus:
    """Verify PostgreSQL vector extension and chunk_embeddings schema without blocking."""
    if not settings.readiness_check_db:
        return "skipped"
    return await anyio.to_thread.run_sync(_check_pgvector_sync, settings, engine)


async def check_database_readiness(
    settings: Settings,
    engine: Engine | None = None,
) -> ProbeStatus:
    """Run synchronous DB readiness probe in a worker thread to avoid blocking the loop."""
    if not settings.readiness_check_db:
        return "skipped"
    return await anyio.to_thread.run_sync(_check_database_sync, settings, engine)


async def check_qdrant_readiness(settings: Settings) -> ProbeStatus:
    """Verify Qdrant HTTP readiness asynchronously with a bounded timeout."""
    if not settings.readiness_check_qdrant:
        return "skipped"

    try:
        headers: dict[str, str] = {}
        target_path = "/readyz"
        if settings.qdrant_api_key is not None and settings.qdrant_api_key.get_secret_value():
            headers["api-key"] = settings.qdrant_api_key.get_secret_value()
            # Verify both Qdrant reachability and API-key authentication in remote/cloud deploys.
            target_path = "/collections"
        async with httpx.AsyncClient(timeout=settings.qdrant_timeout_seconds) as client:
            response = await client.get(
                f"{settings.qdrant_url.rstrip('/')}{target_path}",
                headers=headers,
            )
        return "ok" if response.status_code == status.HTTP_200_OK else "unavailable"
    except Exception as exc:
        logger.warning("Qdrant readiness check failed: %s", type(exc).__name__)
        return "unavailable"


async def _invoke_db_probe(
    probe: DatabaseProbeCallable,
    settings: Settings,
    engine: Engine | None,
) -> ProbeStatus:
    if inspect.iscoroutinefunction(probe):
        return await probe(settings, engine)
    result = await anyio.to_thread.run_sync(probe, settings, engine)
    if inspect.isawaitable(result):
        return await result
    return result


async def _invoke_qdrant_probe(
    probe: QdrantProbeCallable,
    settings: Settings,
) -> ProbeStatus:
    if inspect.iscoroutinefunction(probe):
        return await probe(settings)
    result = await anyio.to_thread.run_sync(probe, settings)
    if inspect.isawaitable(result):
        return await result
    return result


@router.get("/health", response_model=HealthResponse, status_code=status.HTTP_200_OK)
async def health_check(request: Request) -> HealthResponse:
    """Return process liveness status without external dependency calls."""
    settings: Settings = request.app.state.settings
    return HealthResponse(
        status="ok",
        service=settings.app_name,
        version=settings.app_version,
        environment=settings.app_env,
    )


@router.get(
    "/ready",
    response_model=ReadinessResponse,
    responses={
        status.HTTP_200_OK: {"model": ReadinessResponse},
        status.HTTP_503_SERVICE_UNAVAILABLE: {"model": ReadinessResponse},
    },
)
async def readiness_check(request: Request) -> JSONResponse:
    """Return application readiness across configuration and enabled dependencies."""
    settings: Settings = request.app.state.settings
    db_probe: DatabaseProbeCallable = request.app.state.db_probe
    qdrant_probe: QdrantProbeCallable = request.app.state.qdrant_probe
    pgvector_probe: DatabaseProbeCallable = getattr(
        request.app.state, "pgvector_probe", check_pgvector_readiness
    )
    db_engine: Engine | None = getattr(request.app.state, "db_engine", None)

    db_status = await _invoke_db_probe(db_probe, settings, db_engine)
    if settings.vector_store_provider == "pgvector":
        pgvec_status = await _invoke_db_probe(pgvector_probe, settings, db_engine)
        checks: dict[str, ReadinessCheck] = {
            "config": ReadinessCheck(status="ok"),
            "database": ReadinessCheck(status=db_status),
            "pgvector": ReadinessCheck(status=pgvec_status),
        }
    else:
        qdrant_status = await _invoke_qdrant_probe(qdrant_probe, settings)
        checks = {
            "config": ReadinessCheck(status="ok"),
            "database": ReadinessCheck(status=db_status),
            "qdrant": ReadinessCheck(status=qdrant_status),
        }
    allowed_statuses = {"ok"} if settings.app_env == "production" else {"ok", "skipped"}
    is_ready = all(check.status in allowed_statuses for check in checks.values())
    payload = ReadinessResponse(
        status="ready" if is_ready else "not_ready",
        service=settings.app_name,
        version=settings.app_version,
        checks=checks,
    )
    http_status = status.HTTP_200_OK if is_ready else status.HTTP_503_SERVICE_UNAVAILABLE
    return JSONResponse(status_code=http_status, content=payload.model_dump())
