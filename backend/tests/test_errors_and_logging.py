"""Tests for sanitized error envelopes, request ID correlation, and log redaction."""

import json
import logging

from fastapi import Query, Request
from fastapi.testclient import TestClient

from backend.app.core.config import Settings
from backend.app.core.errors import DependencyUnavailableError
from backend.app.core.logging import JsonFormatter, RedactingFilter, redact_sensitive_text
from backend.app.main import create_app


def test_unhandled_exception_preserves_request_id_and_sanitizes_output(caplog) -> None:
    app = create_app(Settings(app_env="test"))

    @app.get("/boom")
    async def boom(request: Request) -> None:
        assert request.state.request_id
        raise RuntimeError("secret-dsn=postgresql://user:supersecret@db:5432/prod")

    client = TestClient(app, raise_server_exceptions=False)
    with caplog.at_level(logging.ERROR):
        response = client.get("/boom", headers={"X-Request-ID": "spoofed-id"})

    assert response.status_code == 500
    payload = response.json()
    header_request_id = response.headers.get("X-Request-ID")
    assert header_request_id is not None and len(header_request_id) == 32
    assert header_request_id != "spoofed-id"
    assert payload["error_code"] == "INTERNAL_ERROR"
    assert payload["message"] == "An internal error occurred."
    assert payload["request_id"] == header_request_id
    assert "supersecret" not in response.text
    assert "RuntimeError" not in response.text
    assert "supersecret" not in caplog.text


def test_app_error_returns_structured_status_and_code() -> None:
    app = create_app(Settings(app_env="test"))

    @app.get("/dep-down")
    async def dep_down() -> None:
        raise DependencyUnavailableError("Vector store is unavailable.")

    client = TestClient(app, raise_server_exceptions=False)
    response = client.get("/dep-down")

    assert response.status_code == 503
    assert response.json()["error_code"] == "DEPENDENCY_UNAVAILABLE"
    assert response.json()["message"] == "Vector store is unavailable."
    assert response.headers["X-Request-ID"] == response.json()["request_id"]


def test_validation_error_uses_sanitized_envelope() -> None:
    app = create_app(Settings(app_env="test"))

    @app.get("/items")
    async def items(limit: int = Query(ge=1, le=50)) -> dict[str, int]:
        return {"limit": limit}

    client = TestClient(app, raise_server_exceptions=False)
    response = client.get("/items?limit=not_an_int")

    assert response.status_code == 422
    payload = response.json()
    assert payload["error_code"] == "VALIDATION_ERROR"
    assert "not_an_int" not in payload["message"]
    assert response.headers["X-Request-ID"] == payload["request_id"]


def test_redact_sensitive_text_masks_tokens_and_dsn_passwords() -> None:
    raw = (
        "Authorization: Bearer abc.def.ghi "
        "groq=gsk_exampleSecretValue123456 "
        "hf=hf_exampleSecretValue123456 "
        "db=postgresql+psycopg://app:MySecretPass@localhost:5432/tutorgpt"
    )
    redacted = redact_sensitive_text(raw)
    assert "abc.def.ghi" not in redacted
    assert "gsk_exampleSecretValue123456" not in redacted
    assert "hf_exampleSecretValue123456" not in redacted
    assert "MySecretPass" not in redacted
    assert "[REDACTED]" in redacted


def test_json_formatter_outputs_redacted_structured_json() -> None:
    record = logging.LogRecord(
        name="tutorgpt.test",
        level=logging.INFO,
        pathname=__file__,
        lineno=1,
        msg="Failed auth with token=%s",
        args=("gsk_exampleSecretValue123456",),
        exc_info=None,
    )
    RedactingFilter().filter(record)
    formatted = JsonFormatter().format(record)
    parsed = json.loads(formatted)
    assert parsed["level"] == "INFO"
    assert "gsk_exampleSecretValue123456" not in parsed["message"]
    assert "[REDACTED" in parsed["message"]


def test_uvicorn_loggers_propagate_to_root_json_handler() -> None:
    create_app(Settings(app_env="test"))
    for name in ("uvicorn", "uvicorn.error", "uvicorn.access"):
        uv_logger = logging.getLogger(name)
        assert uv_logger.propagate is True
        assert uv_logger.handlers == []
