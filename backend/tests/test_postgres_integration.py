"""Real PostgreSQL integration tests for migrations, constraints, and cascade deletion."""

import os
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from pathlib import Path
from uuid import UUID

import pytest
from alembic import command
from alembic.config import Config
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError

from backend.app.core.config import Settings
from backend.app.core.security import purge_expired_sessions
from backend.app.main import create_app
from backend.app.storage.models import DocumentChunkRecord, DocumentRecord, SessionRecord, utc_now
from backend.tests.pdf_fixtures import make_digital_pdf_bytes

_PG_URL = os.getenv("TEST_POSTGRES_URL")

pytestmark = pytest.mark.skipif(
    not _PG_URL,
    reason="TEST_POSTGRES_URL not set; skipping real PostgreSQL integration tests.",
)


def _run_alembic_upgrade(pg_url: str) -> None:
    alembic_ini = Path(__file__).resolve().parents[2] / "alembic.ini"
    cfg = Config(str(alembic_ini))
    cfg.set_main_option("sqlalchemy.url", pg_url)
    command.upgrade(cfg, "head")


def test_postgres_migrations_constraints_and_cascade_delete(tmp_path: Path) -> None:
    assert _PG_URL is not None
    _run_alembic_upgrade(_PG_URL)

    settings = Settings(
        app_env="test",
        database_url=_PG_URL,
        readiness_check_db=True,
        temp_upload_dir=str(tmp_path / "pg_uploads"),
    )
    app = create_app(settings)

    with TestClient(app) as client:
        ready = client.get("/ready")
        assert ready.status_code == 200
        assert ready.json()["checks"]["database"] == {"status": "ok"}

        sess_resp = client.post("/api/v1/sessions")
        assert sess_resp.status_code == 201
        csrf = sess_resp.json()["csrf_token"]
        session_id = sess_resp.json()["session_id"]

        pdf_bytes = make_digital_pdf_bytes(
            [
                "PostgreSQL integration page 1 synthetic lecture notes.",
                "PostgreSQL integration page 2 synthetic syllabus table.",
            ]
        )
        up = client.post(
            "/api/v1/documents",
            files={"file": ("pg_test.pdf", pdf_bytes, "application/pdf")},
            headers={"X-CSRF-Token": csrf},
        )
        assert up.status_code == 201
        doc_id = UUID(up.json()["id"])
        session_uuid = UUID(session_id)

        # Verify PostgreSQL unique constraint & check constraints at DB level
        with app.state.db_session_factory() as db:
            stored_doc = db.scalar(select(DocumentRecord).where(DocumentRecord.id == doc_id))
            assert stored_doc is not None
            assert stored_doc.status == "parsed"

            dup_row = DocumentRecord(
                session_id=stored_doc.session_id,
                filename="dup.pdf",
                content_type="application/pdf",
                content_sha256=stored_doc.content_sha256,
                file_size_bytes=128,
                status="uploaded",
            )
            db.add(dup_row)
            with pytest.raises(IntegrityError):
                db.commit()
            db.rollback()

            invalid_status = DocumentRecord(
                session_id=stored_doc.session_id,
                filename="bad_status.pdf",
                content_type="application/pdf",
                content_sha256="f" * 64,
                file_size_bytes=128,
                status="ready",  # reserved for P1B; forbidden by P1A check constraint
            )
            db.add(invalid_status)
            with pytest.raises(IntegrityError):
                db.commit()
            db.rollback()

        # Verify session deletion cascades to documents and chunks in PostgreSQL
        del_resp = client.delete("/api/v1/sessions/current", headers={"X-CSRF-Token": csrf})
        assert del_resp.status_code == 200

        with app.state.db_session_factory() as db:
            assert db.scalar(select(SessionRecord).where(SessionRecord.id == session_uuid)) is None
            assert db.scalar(select(DocumentRecord).where(DocumentRecord.id == doc_id)) is None
            assert (
                db.scalar(
                    select(DocumentChunkRecord).where(DocumentChunkRecord.document_id == doc_id)
                )
                is None
            )


def test_postgres_expired_session_cleanup_cascades(tmp_path: Path) -> None:
    assert _PG_URL is not None
    _run_alembic_upgrade(_PG_URL)

    settings = Settings(
        app_env="test",
        database_url=_PG_URL,
        temp_upload_dir=str(tmp_path / "pg_uploads_exp"),
    )
    app = create_app(settings)

    with TestClient(app) as client:
        sess_resp = client.post("/api/v1/sessions")
        assert sess_resp.status_code == 201
        csrf = sess_resp.json()["csrf_token"]
        session_id = sess_resp.json()["session_id"]

        pdf_bytes = make_digital_pdf_bytes(["PostgreSQL expiry cascade page text."])
        up = client.post(
            "/api/v1/documents",
            files={"file": ("expire.pdf", pdf_bytes, "application/pdf")},
            headers={"X-CSRF-Token": csrf},
        )
        assert up.status_code == 201
        doc_id = UUID(up.json()["id"])
        session_uuid = UUID(session_id)

        with app.state.db_session_factory() as db:
            sess_row = db.scalar(select(SessionRecord).where(SessionRecord.id == session_uuid))
            assert sess_row is not None
            sess_row.expires_at = utc_now() - timedelta(minutes=5)
            db.commit()

            purged = purge_expired_sessions(db)
            assert purged >= 1
            assert db.scalar(select(SessionRecord).where(SessionRecord.id == session_uuid)) is None
            assert db.scalar(select(DocumentRecord).where(DocumentRecord.id == doc_id)) is None
            assert (
                db.scalar(
                    select(DocumentChunkRecord).where(DocumentChunkRecord.document_id == doc_id)
                )
                is None
            )


def test_postgres_concurrent_quota_and_duplicate_upload_atomicity(tmp_path: Path) -> None:
    assert _PG_URL is not None
    _run_alembic_upgrade(_PG_URL)

    settings = Settings(
        app_env="test",
        database_url=_PG_URL,
        max_documents_per_session=1,
        max_concurrent_ingestions=4,
        upload_rate_limit=20,
        temp_upload_dir=str(tmp_path / "pg_uploads_conc"),
    )
    app = create_app(settings)

    with TestClient(app) as client:
        sess_resp = client.post("/api/v1/sessions")
        assert sess_resp.status_code == 201
        csrf = sess_resp.json()["csrf_token"]
        cookies = dict(client.cookies)

        pdf_a = make_digital_pdf_bytes(["Concurrent Postgres upload A."])
        pdf_b = make_digital_pdf_bytes(["Concurrent Postgres upload B."])

        def _post_doc(name: str, data: bytes) -> int:
            with TestClient(app) as worker_client:
                for ck, cv in cookies.items():
                    worker_client.cookies.set(ck, cv)
                r = worker_client.post(
                    "/api/v1/documents",
                    files={"file": (name, data, "application/pdf")},
                    headers={"X-CSRF-Token": csrf},
                )
                return r.status_code

        with ThreadPoolExecutor(max_workers=2) as pool:
            f1 = pool.submit(_post_doc, "a.pdf", pdf_a)
            f2 = pool.submit(_post_doc, "b.pdf", pdf_b)
            statuses = sorted([f1.result(), f2.result()])
        assert statuses == [201, 422]

        # Also verify concurrent duplicate upload on a fresh session with quota=5
        sess_2 = client.post("/api/v1/sessions")
        csrf_2 = sess_2.json()["csrf_token"]
        cookies_2 = dict(client.cookies)
        app_dup = create_app(
            Settings(
                app_env="test",
                database_url=_PG_URL,
                max_documents_per_session=5,
                max_concurrent_ingestions=4,
                upload_rate_limit=20,
                temp_upload_dir=str(tmp_path / "pg_uploads_dup"),
            )
        )
        shared_pdf = make_digital_pdf_bytes(["Concurrent duplicate Postgres PDF payload."])

        def _post_dup(name: str) -> int:
            with TestClient(app_dup) as wc:
                for ck, cv in cookies_2.items():
                    wc.cookies.set(ck, cv)
                r = wc.post(
                    "/api/v1/documents",
                    files={"file": (name, shared_pdf, "application/pdf")},
                    headers={"X-CSRF-Token": csrf_2},
                )
                return r.status_code

        with ThreadPoolExecutor(max_workers=2) as pool:
            d1 = pool.submit(_post_dup, "dup1.pdf")
            d2 = pool.submit(_post_dup, "dup2.pdf")
            dup_statuses = sorted([d1.result(), d2.result()])
        assert dup_statuses == [201, 409]

        client.delete("/api/v1/sessions/current", headers={"X-CSRF-Token": csrf})
        with TestClient(app_dup) as cleanup_client:
            for ck, cv in cookies_2.items():
                cleanup_client.cookies.set(ck, cv)
            cleanup_client.delete("/api/v1/sessions/current", headers={"X-CSRF-Token": csrf_2})
