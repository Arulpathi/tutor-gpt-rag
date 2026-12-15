"""Tests for /health and /ready endpoints, request IDs, and non-blocking probes."""

import asyncio
import time
from pathlib import Path

import httpx
import pytest
from fastapi.testclient import TestClient

from backend.app.core.config import Settings
from backend.app.main import create_app


def test_health_returns_ok_and_server_generated_request_id(client: TestClient) -> None:
    response = client.get("/health")
    assert response.status_code == 200
    request_id = response.headers.get("X-Request-ID")
    assert request_id is not None and len(request_id) == 32
    assert response.json() == {
        "status": "ok",
        "service": "TutorGPT",
        "version": "0.4.0",
        "environment": "test",
    }


def test_health_ignores_client_supplied_request_id(client: TestClient) -> None:
    response = client.get("/health", headers={"X-Request-ID": "spoofed-client-id"})
    assert response.status_code == 200
    request_id = response.headers["X-Request-ID"]
    assert request_id != "spoofed-client-id"
    assert len(request_id) == 32


def test_ready_with_skipped_optional_probes(client: TestClient) -> None:
    response = client.get("/ready")
    assert response.status_code == 200
    assert response.json() == {
        "status": "ready",
        "service": "TutorGPT",
        "version": "0.4.0",
        "checks": {
            "config": {"status": "ok"},
            "database": {"status": "skipped"},
            "qdrant": {"status": "skipped"},
        },
    }


def test_ready_checks_sqlite_database_and_reuses_lifespan_engine(tmp_path: Path) -> None:
    db_path = tmp_path / "ready_check.db"
    settings = Settings(
        app_env="test",
        database_url=f"sqlite:///{db_path.as_posix()}",
        readiness_check_db=True,
        readiness_check_qdrant=False,
    )
    app = create_app(settings)
    with TestClient(app) as lifespan_client:
        assert app.state.db_engine is not None
        response = lifespan_client.get("/ready")
        assert response.status_code == 200
        assert response.json()["status"] == "ready"
        assert response.json()["checks"]["database"] == {"status": "ok"}


def test_ready_returns_503_when_database_unavailable() -> None:
    settings = Settings(app_env="test", readiness_check_db=True, readiness_check_qdrant=False)
    app = create_app(
        settings,
        db_probe=lambda _s, _e: "unavailable",
        qdrant_probe=lambda _s: "skipped",
    )
    client = TestClient(app)

    response = client.get("/ready")
    assert response.status_code == 503
    assert response.json()["status"] == "not_ready"
    assert response.json()["checks"]["database"] == {"status": "unavailable"}


def test_ready_returns_503_when_qdrant_unavailable() -> None:
    settings = Settings(app_env="test", readiness_check_db=False, readiness_check_qdrant=True)
    app = create_app(
        settings,
        db_probe=lambda _s, _e: "skipped",
        qdrant_probe=lambda _s: "unavailable",
    )
    client = TestClient(app)

    response = client.get("/ready")
    assert response.status_code == 503
    assert response.json()["status"] == "not_ready"
    assert response.json()["checks"]["qdrant"] == {"status": "unavailable"}


@pytest.mark.anyio
async def test_slow_sync_db_probe_does_not_block_health_endpoint() -> None:
    def slow_sync_probe(_settings: Settings, _engine: object) -> str:
        time.sleep(0.25)
        return "ok"

    settings = Settings(app_env="test", readiness_check_db=True, readiness_check_qdrant=False)
    app = create_app(
        settings,
        db_probe=slow_sync_probe,  # type: ignore[arg-type]
        qdrant_probe=lambda _s: "skipped",
    )

    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as async_client:
        ready_task = asyncio.create_task(async_client.get("/ready"))
        await asyncio.sleep(0.03)
        started = time.perf_counter()
        health_resp = await async_client.get("/health")
        health_elapsed = time.perf_counter() - started
        ready_resp = await ready_task

    assert health_resp.status_code == 200
    assert health_elapsed < 0.18
    assert ready_resp.status_code == 200
