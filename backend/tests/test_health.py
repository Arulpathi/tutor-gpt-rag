"""Tests for /health and /ready endpoints."""

from pathlib import Path

from fastapi.testclient import TestClient

from backend.app.core.config import Settings
from backend.app.main import create_app


def test_health_returns_ok_and_request_id(client: TestClient) -> None:
    response = client.get("/health")
    assert response.status_code == 200
    assert response.headers.get("X-Request-ID")
    assert response.json() == {
        "status": "ok",
        "service": "TutorGPT",
        "version": "0.1.0",
        "environment": "test",
    }


def test_health_preserves_valid_client_request_id(client: TestClient) -> None:
    response = client.get("/health", headers={"X-Request-ID": "req-12345678"})
    assert response.status_code == 200
    assert response.headers["X-Request-ID"] == "req-12345678"


def test_ready_with_skipped_optional_probes(client: TestClient) -> None:
    response = client.get("/ready")
    assert response.status_code == 200
    assert response.json() == {
        "status": "ready",
        "service": "TutorGPT",
        "version": "0.1.0",
        "checks": {
            "config": {"status": "ok"},
            "database": {"status": "skipped"},
            "qdrant": {"status": "skipped"},
        },
    }


def test_ready_checks_sqlite_database_when_enabled(tmp_path: Path) -> None:
    db_path = tmp_path / "ready_check.db"
    settings = Settings(
        app_env="test",
        database_url=f"sqlite:///{db_path.as_posix()}",
        readiness_check_db=True,
        readiness_check_qdrant=False,
    )
    app = create_app(settings)
    client = TestClient(app)

    response = client.get("/ready")
    assert response.status_code == 200
    assert response.json()["status"] == "ready"
    assert response.json()["checks"]["database"] == {"status": "ok"}


def test_ready_returns_503_when_database_unavailable() -> None:
    settings = Settings(app_env="test", readiness_check_db=True, readiness_check_qdrant=False)
    app = create_app(
        settings,
        db_probe=lambda _s: "unavailable",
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
        db_probe=lambda _s: "skipped",
        qdrant_probe=lambda _s: "unavailable",
    )
    client = TestClient(app)

    response = client.get("/ready")
    assert response.status_code == 503
    assert response.json()["status"] == "not_ready"
    assert response.json()["checks"]["qdrant"] == {"status": "unavailable"}
