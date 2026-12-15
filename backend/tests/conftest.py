"""Shared pytest fixtures for TutorGPT P0 tests."""

import pytest
from fastapi.testclient import TestClient

from backend.app.core.config import Settings
from backend.app.main import create_app


@pytest.fixture()
def test_settings() -> Settings:
    """Return isolated deterministic test settings."""
    return Settings(
        app_env="test",
        embedding_provider="fake",
        llm_provider="fake",
        qdrant_mode="memory",
        readiness_check_db=False,
        readiness_check_qdrant=False,
    )


@pytest.fixture()
def client(test_settings: Settings) -> TestClient:
    """Return a TestClient bound to an isolated FastAPI app."""
    app = create_app(test_settings)
    return TestClient(app, raise_server_exceptions=False)
