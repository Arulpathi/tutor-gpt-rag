"""Tests for anonymous session credentials, expiry, CSRF, and rate limiting."""

from datetime import timedelta
from pathlib import Path

from fastapi.testclient import TestClient
from sqlalchemy import select

from backend.app.core.config import Settings
from backend.app.core.rate_limit import SlidingWindowRateLimiter
from backend.app.core.security import hash_session_token
from backend.app.main import create_app
from backend.app.storage.database import Base
from backend.app.storage.models import SessionRecord, utc_now


def _build_session_app(
    tmp_path: Path,
    *,
    ttl_seconds: int = 3600,
    session_rate_limit: int = 20,
) -> tuple[object, Settings]:
    db_path = tmp_path / "sessions_test.db"
    settings = Settings(
        app_env="test",
        database_url=f"sqlite:///{db_path.as_posix()}",
        session_ttl_seconds=ttl_seconds,
        session_create_rate_limit=session_rate_limit,
        rate_limit_window_seconds=60,
        temp_upload_dir=str(tmp_path / "uploads"),
    )
    app = create_app(settings)
    Base.metadata.create_all(bind=app.state.db_engine)
    return app, settings


def test_session_create_stores_only_hash_and_retrieves_current(tmp_path: Path) -> None:
    app, settings = _build_session_app(tmp_path)
    with TestClient(app) as client:  # type: ignore[arg-type]
        resp = client.post("/api/v1/sessions")
        assert resp.status_code == 201
        data = resp.json()
        assert data["document_count"] == 0
        assert data["storage_used_bytes"] == 0
        assert data["csrf_token"]

        raw_cookie = client.cookies.get(settings.session_cookie_name)
        assert raw_cookie is not None
        expected_hash = hash_session_token(raw_cookie, settings.effective_session_secret)

        with app.state.db_session_factory() as db:  # type: ignore[attr-defined]
            stored = db.scalar(select(SessionRecord))
            assert stored is not None
            assert stored.token_hash == expected_hash
            assert stored.token_hash != raw_cookie

        current = client.get("/api/v1/sessions/current")
        assert current.status_code == 200
        assert current.json()["session_id"] == data["session_id"]


def test_missing_or_invalid_session_rejected_with_401(tmp_path: Path) -> None:
    app, settings = _build_session_app(tmp_path)
    with TestClient(app) as client:  # type: ignore[arg-type]
        assert client.get("/api/v1/sessions/current").status_code == 401
        assert (
            client.get(
                "/api/v1/sessions/current",
                headers={"Authorization": "Bearer totally-invalid-token"},
            ).status_code
            == 401
        )
        client.cookies.set(settings.session_cookie_name, "forged-cookie-value")
        assert client.get("/api/v1/sessions/current").status_code == 401


def test_client_supplied_session_id_is_not_trusted_for_auth(tmp_path: Path) -> None:
    app, _ = _build_session_app(tmp_path)
    with TestClient(app) as client:  # type: ignore[arg-type]
        created = client.post("/api/v1/sessions").json()
        client.cookies.clear()
        resp = client.get(
            f"/api/v1/sessions/current?session_id={created['session_id']}",
            headers={"X-Session-ID": created["session_id"]},
        )
        assert resp.status_code == 401


def test_expired_session_rejected_and_purged(tmp_path: Path) -> None:
    app, _ = _build_session_app(tmp_path)
    with TestClient(app) as client:  # type: ignore[arg-type]
        created = client.post("/api/v1/sessions").json()

        with app.state.db_session_factory() as db:  # type: ignore[attr-defined]
            record = db.scalar(select(SessionRecord))
            assert record is not None
            record.expires_at = utc_now() - timedelta(seconds=10)
            db.commit()

        expired_resp = client.get("/api/v1/sessions/current")
        assert expired_resp.status_code == 401

        with app.state.db_session_factory() as db:  # type: ignore[attr-defined]
            assert db.scalar(select(SessionRecord)) is None
        assert created["session_id"]


def test_delete_session_requires_csrf_for_cookie_auth_and_cleans_up(tmp_path: Path) -> None:
    app, _ = _build_session_app(tmp_path)
    with TestClient(app) as client:  # type: ignore[arg-type]
        created = client.post("/api/v1/sessions").json()

        missing_csrf = client.delete("/api/v1/sessions/current")
        assert missing_csrf.status_code == 403
        assert missing_csrf.json()["error_code"] == "CSRF_VALIDATION_FAILED"

        cross_site = client.delete(
            "/api/v1/sessions/current",
            headers={
                "X-CSRF-Token": created["csrf_token"],
                "Sec-Fetch-Site": "cross-site",
            },
        )
        assert cross_site.status_code == 403
        assert cross_site.json()["error_code"] == "CSRF_ORIGIN_DENIED"

        deleted = client.delete(
            "/api/v1/sessions/current",
            headers={"X-CSRF-Token": created["csrf_token"]},
        )
        assert deleted.status_code == 200
        assert deleted.json()["status"] == "deleted"
        assert client.get("/api/v1/sessions/current").status_code == 401


def test_session_creation_rate_limit_enforced(tmp_path: Path) -> None:
    app, _ = _build_session_app(tmp_path, session_rate_limit=2)
    with TestClient(app) as client:  # type: ignore[arg-type]
        assert client.post("/api/v1/sessions").status_code == 201
        assert client.post("/api/v1/sessions").status_code == 201
        limited = client.post("/api/v1/sessions")
        assert limited.status_code == 429
        assert limited.json()["error_code"] == "RATE_LIMIT_EXCEEDED"
        assert "Retry-After" in limited.headers


def test_session_create_rejects_cross_site_and_disallowed_origin(tmp_path: Path) -> None:
    app, _ = _build_session_app(tmp_path)
    with TestClient(app) as client:  # type: ignore[arg-type]
        cross_site = client.post("/api/v1/sessions", headers={"Sec-Fetch-Site": "cross-site"})
        assert cross_site.status_code == 403
        assert cross_site.json()["error_code"] == "CSRF_ORIGIN_DENIED"

        bad_origin = client.post(
            "/api/v1/sessions",
            headers={"Origin": "https://attacker.example.com"},
        )
        assert bad_origin.status_code == 403
        assert bad_origin.json()["error_code"] == "CSRF_ORIGIN_DENIED"


def test_rate_limiter_bounds_tracked_key_growth() -> None:
    limiter = SlidingWindowRateLimiter(max_keys=3)
    for idx in range(10):
        allowed, _ = limiter.check_and_record(f"ip-{idx}", limit=5, window_seconds=60)
        assert allowed is True
    assert limiter.tracked_key_count <= 3


def test_cookie_session_takes_precedence_over_gateway_bearer_and_keeps_csrf(tmp_path: Path) -> None:
    app, _ = _build_session_app(tmp_path)
    with TestClient(app) as client:  # type: ignore[arg-type]
        created = client.post("/api/v1/sessions").json()

        # Simulate HF private Space gateway forwarding Authorization Bearer token alongside cookie
        current = client.get(
            "/api/v1/sessions/current",
            headers={"Authorization": "Bearer hf_gateway_proxy_token_ignored"},
        )
        assert current.status_code == 200
        assert current.json()["session_id"] == created["session_id"]

        # Cookie auth path MUST still require matching CSRF header on state-changing requests
        no_csrf = client.delete(
            "/api/v1/sessions/current",
            headers={"Authorization": "Bearer hf_gateway_proxy_token_ignored"},
        )
        assert no_csrf.status_code == 403
        assert no_csrf.json()["error_code"] == "CSRF_VALIDATION_FAILED"

        with_csrf = client.delete(
            "/api/v1/sessions/current",
            headers={
                "Authorization": "Bearer hf_gateway_proxy_token_ignored",
                "X-CSRF-Token": created["csrf_token"],
            },
        )
        assert with_csrf.status_code == 200
