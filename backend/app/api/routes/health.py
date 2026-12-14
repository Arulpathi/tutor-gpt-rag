"""Liveness and readiness endpoints."""

import logging
from collections.abc import Callable
from typing import Literal

import httpx
from fastapi import APIRouter, Request, status
from fastapi.responses import JSONResponse
from sqlalchemy import create_engine, text

from backend.app.core.config import Settings
from backend.app.schemas.health import HealthResponse, ReadinessCheck, ReadinessResponse

logger = logging.getLogger(__name__)
router = APIRouter(tags=["health"])

ProbeStatus = Literal["ok", "skipped", "unavailable"]
ProbeCallable = Callable[[Settings], ProbeStatus]


def check_database_readiness(settings: Settings) -> ProbeStatus:
    """Verify metadata database connectivity when readiness checks are enabled."""
    if not settings.readiness_check_db:
        return "skipped"

    engine = None
    try:
        engine = create_engine(settings.database_url, pool_pre_ping=True)
        with engine.connect() as connection:
            connection.execute(text("SELECT 1"))
        return "ok"
    except Exception as exc:
        logger.warning("Database readiness check failed: %s", type(exc).__name__)
        return "unavailable"
    finally:
        if engine is not None:
            engine.dispose()


def check_qdrant_readiness(settings: Settings) -> ProbeStatus:
    """Verify Qdrant HTTP readiness endpoint when readiness checks are enabled."""
    if not settings.readiness_check_qdrant:
        return "skipped"

    try:
        headers: dict[str, str] = {}
        if settings.qdrant_api_key is not None:
            headers["api-key"] = settings.qdrant_api_key.get_secret_value()
        response = httpx.get(
            f"{settings.qdrant_url.rstrip('/')}/readyz",
            headers=headers,
            timeout=2.0,
        )
        return "ok" if response.status_code == status.HTTP_200_OK else "unavailable"
    except Exception as exc:
        logger.warning("Qdrant readiness check failed: %s", type(exc).__name__)
        return "unavailable"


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
    db_probe: ProbeCallable = request.app.state.db_probe
    qdrant_probe: ProbeCallable = request.app.state.qdrant_probe

    checks: dict[str, ReadinessCheck] = {
        "config": ReadinessCheck(status="ok"),
        "database": ReadinessCheck(status=db_probe(settings)),
        "qdrant": ReadinessCheck(status=qdrant_probe(settings)),
    }
    is_ready = all(check.status in {"ok", "skipped"} for check in checks.values())
    payload = ReadinessResponse(
        status="ready" if is_ready else "not_ready",
        service=settings.app_name,
        version=settings.app_version,
        checks=checks,
    )
    http_status = status.HTTP_200_OK if is_ready else status.HTTP_503_SERVICE_UNAVAILABLE
    return JSONResponse(status_code=http_status, content=payload.model_dump())
