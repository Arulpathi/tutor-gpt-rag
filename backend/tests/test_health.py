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


def test_production_ready_rejects_skipped_probes() -> None:
    from pydantic import SecretStr

    settings = Settings(
        app_env="production",
        session_secret=SecretStr("a_very_strong_random_session_secret_value_123456"),
        proxy_shared_secret=SecretStr("a_very_strong_proxy_shared_secret_value_123"),
        database_url="postgresql+psycopg://u:p@localhost/db",
        qdrant_mode="remote",
        qdrant_api_key=SecretStr("qdrant-key"),
        readiness_check_db=True,
        readiness_check_qdrant=True,
        allowed_origins="https://tutorgpt.example.com",
        session_cookie_secure=True,
    )
    app = create_app(
        settings,
        db_probe=lambda _s, _e: "ok",
        qdrant_probe=lambda _s: "skipped",
    )
    client = TestClient(app)
    resp = client.get("/ready")
    assert resp.status_code == 503
    assert resp.json()["status"] == "not_ready"


@pytest.mark.anyio
async def test_qdrant_readiness_checks_collections_with_api_key(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from pydantic import SecretStr

    from backend.app.api.routes.health import check_qdrant_readiness

    captured: dict[str, object] = {}

    class _MockClient:
        def __init__(self, **_kwargs: object) -> None:
            pass

        async def __aenter__(self) -> "_MockClient":
            return self

        async def __aexit__(self, *_args: object) -> None:
            pass

        async def get(self, url: str, headers: dict[str, str] | None = None) -> httpx.Response:
            captured["url"] = url
            captured["headers"] = headers or {}
            return httpx.Response(status_code=401)

    monkeypatch.setattr(httpx, "AsyncClient", _MockClient)
    settings = Settings(
        app_env="test",
        readiness_check_qdrant=True,
        qdrant_url="https://cluster.example.cloud.qdrant.io:6333",
        qdrant_api_key=SecretStr("secret-qdrant-key"),
    )
    status_result = await check_qdrant_readiness(settings)
    assert captured["url"] == "https://cluster.example.cloud.qdrant.io:6333/collections"
    assert captured["headers"] == {"api-key": "secret-qdrant-key"}
    assert status_result == "unavailable"


def test_pgvector_readiness_reporting_and_fail_closed(tmp_path: Path) -> None:
    from pydantic import SecretStr

    db_path = tmp_path / "pgvec_ready.db"
    test_settings = Settings(
        app_env="test",
        vector_store_provider="qdrant",
        database_url=f"sqlite:///{db_path.as_posix()}",
    )
    assert test_settings.vector_store_provider == "qdrant"

    prod_settings = Settings(
        app_env="production",
        vector_store_provider="pgvector",
        session_secret=SecretStr("a_very_strong_random_session_secret_value_123456"),
        proxy_shared_secret=SecretStr("a_very_strong_proxy_shared_secret_value_123"),
        database_url="postgresql+psycopg://u:p@localhost/db",
        readiness_check_db=True,
        allowed_origins="https://tutorgpt.example.com",
        session_cookie_secure=True,
    )
    app_ok = create_app(
        prod_settings,
        db_probe=lambda _s, _e: "ok",
        pgvector_probe=lambda _s, _e: "ok",
    )
    resp_ok = TestClient(app_ok).get("/ready")
    assert resp_ok.status_code == 200
    assert resp_ok.json()["checks"] == {
        "config": {"status": "ok"},
        "database": {"status": "ok"},
        "pgvector": {"status": "ok"},
    }

    app_bad = create_app(
        prod_settings,
        db_probe=lambda _s, _e: "ok",
        pgvector_probe=lambda _s, _e: "unavailable",
    )
    resp_bad = TestClient(app_bad).get("/ready")
    assert resp_bad.status_code == 503
    assert resp_bad.json()["status"] == "not_ready"
    assert resp_bad.json()["checks"]["pgvector"] == {"status": "unavailable"}
