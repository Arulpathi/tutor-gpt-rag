"""Real PostgreSQL integration tests for migrations, constraints, and cascade deletion."""

import os
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from pathlib import Path
from uuid import UUID, uuid4

import pytest
from alembic import command
from alembic.config import Config
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError

from backend.app.core.config import Settings
from backend.app.core.security import purge_expired_sessions
from backend.app.main import create_app
from backend.app.storage.models import (
    ConversationMessageRecord,
    ConversationRecord,
    DocumentChunkRecord,
    DocumentRecord,
    SessionRecord,
    VectorCleanupOutbox,
    utc_now,
)
from backend.tests.pdf_fixtures import make_digital_pdf_bytes

_PG_URL = os.getenv("TEST_POSTGRES_URL")
_QDRANT_URL = os.getenv("TEST_QDRANT_URL")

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
                status="unknown_state",
            )
            db.add(invalid_status)
            with pytest.raises(IntegrityError):
                db.commit()
            db.rollback()

            invalid_stage = DocumentRecord(
                session_id=stored_doc.session_id,
                filename="bad_stage.pdf",
                content_type="application/pdf",
                content_sha256="e" * 64,
                file_size_bytes=128,
                status="failed",
                failure_stage="unknown",
            )
            db.add(invalid_stage)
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

        with TestClient(app) as cleanup_first:
            for ck, cv in cookies.items():
                cleanup_first.cookies.set(ck, cv)
            assert (
                cleanup_first.delete(
                    "/api/v1/sessions/current", headers={"X-CSRF-Token": csrf}
                ).status_code
                == 200
            )
        with TestClient(app_dup) as cleanup_client:
            for ck, cv in cookies_2.items():
                cleanup_client.cookies.set(ck, cv)
            assert (
                cleanup_client.delete(
                    "/api/v1/sessions/current", headers={"X-CSRF-Token": csrf_2}
                ).status_code
                == 200
            )


def test_postgres_and_qdrant_indexing_retrieval_and_outbox_deletion(tmp_path: Path) -> None:
    assert _PG_URL is not None
    _run_alembic_upgrade(_PG_URL)

    qdrant_mode = "remote" if _QDRANT_URL else "memory"
    collection_name = f"tutorgpt_pg_test_{uuid4().hex[:8]}"
    settings = Settings(
        app_env="test",
        database_url=_PG_URL,
        embedding_provider="fake",
        qdrant_mode=qdrant_mode,
        qdrant_url=_QDRANT_URL or "http://localhost:6333",
        qdrant_collection=collection_name,
        readiness_check_db=True,
        readiness_check_qdrant=(qdrant_mode == "remote"),
        temp_upload_dir=str(tmp_path / "pg_qdrant_uploads"),
    )
    app = create_app(settings)

    with TestClient(app) as client:
        if qdrant_mode == "remote":
            ready = client.get("/ready")
            assert ready.status_code == 200
            assert ready.json()["checks"]["qdrant"] == {"status": "ok"}

        sess = client.post("/api/v1/sessions")
        assert sess.status_code == 201
        csrf = sess.json()["csrf_token"]

        pdf_bytes = make_digital_pdf_bytes(
            [
                "CS204-FICT covers Reciprocal Rank Fusion with k = 60 and ERR_TOKEN_BUDGET.",
                "Page two explains PostgreSQL vector_cleanup_outbox deletion semantics.",
            ]
        )
        up = client.post(
            "/api/v1/documents",
            files={"file": ("course_notes.pdf", pdf_bytes, "application/pdf")},
            headers={"X-CSRF-Token": csrf},
        )
        assert up.status_code == 201
        doc_id = up.json()["id"]

        idx = client.post(f"/api/v1/documents/{doc_id}/index", headers={"X-CSRF-Token": csrf})
        assert idx.status_code == 200
        idx_body = idx.json()
        assert idx_body["status"] == "ready"
        assert idx_body["indexed_chunk_count"] == idx_body["chunk_count"]
        assert idx_body["embedding_model"] == "BAAI/bge-small-en-v1.5"

        # Idempotent second index returns ready immediately
        idx_again = client.post(f"/api/v1/documents/{doc_id}/index", headers={"X-CSRF-Token": csrf})
        assert idx_again.status_code == 200
        assert idx_again.json()["status"] == "ready"

        for mode in ("dense", "bm25", "hybrid"):
            search_resp = client.post(
                "/api/v1/retrieval/search",
                json={"query": "ERR_TOKEN_BUDGET Reciprocal Rank Fusion", "retrieval_mode": mode},
                headers={"X-CSRF-Token": csrf},
            )
            assert search_resp.status_code == 200
            results = search_resp.json()["results"]
            assert len(results) >= 1
            assert results[0]["document_id"] == doc_id
            assert results[0]["page_number"] == 1
            assert "Reciprocal Rank Fusion" in results[0]["text"]

        # Document deletion cleans PG + Qdrant and drains outbox
        del_doc = client.delete(f"/api/v1/documents/{doc_id}", headers={"X-CSRF-Token": csrf})
        assert del_doc.status_code == 200

        with app.state.db_session_factory() as db:
            pending_outbox = db.scalar(
                select(VectorCleanupOutbox).where(VectorCleanupOutbox.document_id == UUID(doc_id))
            )
            assert pending_outbox is None

        search_after_del = client.post(
            "/api/v1/retrieval/search",
            json={"query": "ERR_TOKEN_BUDGET", "retrieval_mode": "hybrid"},
            headers={"X-CSRF-Token": csrf},
        )
        assert search_after_del.status_code == 409
        assert search_after_del.json()["error_code"] == "NO_INDEXED_DOCUMENTS"

        client.delete("/api/v1/sessions/current", headers={"X-CSRF-Token": csrf})
        if qdrant_mode == "remote":
            app.state.vector_store._get_client().delete_collection(collection_name)


def test_postgres_and_qdrant_conversations_chat_and_cascades(tmp_path: Path) -> None:
    assert _PG_URL is not None
    _run_alembic_upgrade(_PG_URL)

    qdrant_mode = "remote" if _QDRANT_URL else "memory"
    collection_name = f"tutorgpt_p1c_pg_{uuid4().hex[:8]}"
    settings = Settings(
        app_env="test",
        database_url=_PG_URL,
        embedding_provider="fake",
        llm_provider="fake",
        qdrant_mode=qdrant_mode,
        qdrant_url=_QDRANT_URL or "http://localhost:6333",
        qdrant_collection=collection_name,
        temp_upload_dir=str(tmp_path / "pg_p1c_uploads"),
    )
    app = create_app(settings)

    with TestClient(app) as client:
        sess = client.post("/api/v1/sessions").json()
        csrf = sess["csrf_token"]
        session_uuid = UUID(sess["session_id"])

        pdf_bytes = make_digital_pdf_bytes(
            ["PostgreSQL P1C verification covers smoothing constant k = 60 and citations."]
        )
        up = client.post(
            "/api/v1/documents",
            files={"file": ("p1c_pg.pdf", pdf_bytes, "application/pdf")},
            headers={"X-CSRF-Token": csrf},
        )
        assert up.status_code == 201
        doc_id = up.json()["id"]
        assert (
            client.post(
                f"/api/v1/documents/{doc_id}/index", headers={"X-CSRF-Token": csrf}
            ).status_code
            == 200
        )

        chat_resp = client.post(
            "/api/v1/chat",
            json={"query": "What smoothing constant k does PostgreSQL P1C cover?"},
            headers={"X-CSRF-Token": csrf},
        )
        assert chat_resp.status_code == 200
        chat_body = chat_resp.json()
        conv_id = UUID(chat_body["conversation_id"])
        assert chat_body["answer_status"] == "answered"
        assert len(chat_body["citations"]) >= 1

        # Verify DB check constraint on answer_status rejects bogus value in PostgreSQL
        with app.state.db_session_factory() as db:
            bad_msg = ConversationMessageRecord(
                conversation_id=conv_id,
                sequence_number=99,
                role="assistant",
                content="bad",
                answer_status="bogus_status",
            )
            db.add(bad_msg)
            with pytest.raises(IntegrityError):
                db.commit()
            db.rollback()

        # Deleting document redacts citation excerpts & assistant prose in PostgreSQL
        assert (
            client.delete(f"/api/v1/documents/{doc_id}", headers={"X-CSRF-Token": csrf}).status_code
            == 200
        )
        detail = client.get(f"/api/v1/conversations/{conv_id}").json()
        assert (
            detail["messages"][1]["content"]
            == "[Response redacted because a cited source document was deleted.]"
        )
        assert detail["messages"][1]["citations"][0]["source_deleted"] is True

        # Deleting session cascades conversations and messages in PostgreSQL
        assert (
            client.delete("/api/v1/sessions/current", headers={"X-CSRF-Token": csrf}).status_code
            == 200
        )
        with app.state.db_session_factory() as db:
            assert (
                db.scalar(
                    select(ConversationRecord).where(ConversationRecord.session_id == session_uuid)
                )
                is None
            )
            assert (
                db.scalar(
                    select(ConversationMessageRecord).where(
                        ConversationMessageRecord.conversation_id == conv_id
                    )
                )
                is None
            )
        if qdrant_mode == "remote":
            app.state.vector_store._get_client().delete_collection(collection_name)


def test_postgres_concurrent_conversation_creation_and_turn_quotas(tmp_path: Path) -> None:
    assert _PG_URL is not None
    _run_alembic_upgrade(_PG_URL)

    qdrant_mode = "remote" if _QDRANT_URL else "memory"
    collection_name = f"tutorgpt_conc_{uuid4().hex[:8]}"
    settings_a = Settings(
        app_env="test",
        database_url=_PG_URL,
        embedding_provider="fake",
        llm_provider="fake",
        qdrant_mode=qdrant_mode,
        qdrant_url=_QDRANT_URL or "http://localhost:6333",
        qdrant_collection=collection_name,
        max_conversations_per_session=1,
        max_messages_per_conversation=2,
        temp_upload_dir=str(tmp_path / "pg_conv_conc_a"),
    )
    settings_b = Settings(
        app_env="test",
        database_url=_PG_URL,
        embedding_provider="fake",
        llm_provider="fake",
        qdrant_mode=qdrant_mode,
        qdrant_url=_QDRANT_URL or "http://localhost:6333",
        qdrant_collection=collection_name,
        max_conversations_per_session=5,
        max_messages_per_conversation=2,
        temp_upload_dir=str(tmp_path / "pg_conv_conc_b"),
    )
    app1 = create_app(settings_a)
    app2 = create_app(settings_a)

    # 1. Atomic max_conversations_per_session=1 across POST /api/v1/conversations AND POST /chat
    with TestClient(app1) as c1:
        sess = c1.post("/api/v1/sessions").json()
        csrf = sess["csrf_token"]
        cookies = dict(c1.cookies)

        def _create_conv(app_inst, title: str) -> int:
            with TestClient(app_inst) as wc:
                for ck, cv in cookies.items():
                    wc.cookies.set(ck, cv)
                return wc.post(
                    "/api/v1/conversations",
                    json={"title": title},
                    headers={"X-CSRF-Token": csrf},
                ).status_code

        with ThreadPoolExecutor(max_workers=2) as pool:
            f1 = pool.submit(_create_conv, app1, "C1")
            f2 = pool.submit(_create_conv, app2, "C2")
            statuses = sorted([f1.result(), f2.result()])
        assert statuses == [201, 422]
        c1.delete("/api/v1/sessions/current", headers={"X-CSRF-Token": csrf})

        # Concurrent new-conversation creation via POST /api/v1/chat (conversation_id=None)
        sess_c = c1.post("/api/v1/sessions").json()
        csrf_c = sess_c["csrf_token"]
        cookies_c = dict(c1.cookies)
        pdf = make_digital_pdf_bytes(["PG concurrency test smoothing constant k = 60."])
        up = c1.post(
            "/api/v1/documents",
            files={"file": ("conc.pdf", pdf, "application/pdf")},
            headers={"X-CSRF-Token": csrf_c},
        )
        assert up.status_code == 201
        doc_c = up.json()["id"]
        assert (
            c1.post(
                f"/api/v1/documents/{doc_c}/index", headers={"X-CSRF-Token": csrf_c}
            ).status_code
            == 200
        )

        def _chat_new_conv(app_inst, q: str) -> int:
            with TestClient(app_inst) as wc:
                for ck, cv in cookies_c.items():
                    wc.cookies.set(ck, cv)
                return wc.post(
                    "/api/v1/chat",
                    json={"query": q},
                    headers={"X-CSRF-Token": csrf_c},
                ).status_code

        with ThreadPoolExecutor(max_workers=2) as pool:
            cf1 = pool.submit(_chat_new_conv, app1, "New conv race smoothing constant 1")
            cf2 = pool.submit(_chat_new_conv, app2, "New conv race smoothing constant 2")
            new_conv_statuses = sorted([cf1.result(), cf2.result()])
        assert new_conv_statuses == [200, 422]
        c1.delete("/api/v1/sessions/current", headers={"X-CSRF-Token": csrf_c})

    # 2. Multi-worker PG row locks serialize concurrent turns & enforce message limit=2
    worker1 = create_app(settings_b)
    worker2 = create_app(settings_b)
    with TestClient(worker1) as c_main:
        sess2 = c_main.post("/api/v1/sessions").json()
        csrf2 = sess2["csrf_token"]
        cookies2 = dict(c_main.cookies)
        pdf2 = make_digital_pdf_bytes(["Multi-worker PG lock test smoothing constant k = 60."])
        up2 = c_main.post(
            "/api/v1/documents",
            files={"file": ("conc2.pdf", pdf2, "application/pdf")},
            headers={"X-CSRF-Token": csrf2},
        )
        assert up2.status_code == 201
        doc2 = up2.json()["id"]
        assert (
            c_main.post(
                f"/api/v1/documents/{doc2}/index", headers={"X-CSRF-Token": csrf2}
            ).status_code
            == 200
        )

        conv_id = c_main.post(
            "/api/v1/conversations",
            json={"title": "Race Conv"},
            headers={"X-CSRF-Token": csrf2},
        ).json()["id"]

        def _chat_turn(app_inst, q: str) -> int:
            with TestClient(app_inst) as wc:
                for ck, cv in cookies2.items():
                    wc.cookies.set(ck, cv)
                return wc.post(
                    "/api/v1/chat",
                    json={"conversation_id": conv_id, "query": q},
                    headers={"X-CSRF-Token": csrf2},
                ).status_code

        with ThreadPoolExecutor(max_workers=2) as pool:
            t1 = pool.submit(_chat_turn, worker1, "Concurrent PG turn smoothing constant 1")
            t2 = pool.submit(_chat_turn, worker2, "Concurrent PG turn smoothing constant 2")
            chat_statuses = sorted([t1.result(), t2.result()])
        assert chat_statuses == [200, 409]
        detail = c_main.get(f"/api/v1/conversations/{conv_id}").json()
        assert detail["conversation"]["message_count"] == 2
        assert [m["sequence_number"] for m in detail["messages"]] == [1, 2]
        c_main.delete("/api/v1/sessions/current", headers={"X-CSRF-Token": csrf2})
        if qdrant_mode == "remote" and _QDRANT_URL:
            from qdrant_client import QdrantClient

            cleanup_client = QdrantClient(url=_QDRANT_URL)
            try:
                cleanup_client.delete_collection(collection_name)
            finally:
                cleanup_client.close()


def test_postgres_persistent_global_budget_and_session_mode_concurrency(tmp_path: Path) -> None:
    """Verify PostgreSQL FOR UPDATE enforces global ingestion budget across concurrent sessions."""
    from backend.app.storage.budgets import consume_persistent_global_budget

    assert _PG_URL is not None
    settings = Settings(
        app_env="test",
        database_url=_PG_URL,
        personal_workspace_enabled=True,
        global_max_personal_sessions_per_window=20,
        global_max_ingestions_per_window=2,
        max_concurrent_ingestions=4,
        upload_rate_limit=50,
        session_create_rate_limit=50,
        temp_upload_dir=str(tmp_path / "pg_p4_budget"),
    )
    app = create_app(settings)
    with app.state.db_engine.begin() as conn:  # type: ignore[attr-defined]
        conn.exec_driver_sql("DELETE FROM global_budget_windows")

    worker_a = create_app(settings)
    worker_b = create_app(settings)
    with (
        TestClient(app) as c_main,  # type: ignore[arg-type]
        TestClient(worker_a) as _,  # type: ignore[arg-type]
        TestClient(worker_b) as _,  # type: ignore[arg-type]
    ):
        s_ids: list[str] = []

        def _create_personal(idx: int) -> tuple[int, str | None, str | None]:
            with TestClient(worker_a if idx % 2 == 0 else worker_b) as wc:  # type: ignore[arg-type]
                r = wc.post("/api/v1/sessions", json={"mode": "personal"})
                if r.status_code != 201:
                    return r.status_code, None, None
                sid = r.json()["session_id"]
                csrf = r.json()["csrf_token"]
                # Verify upload within concurrent 2-slot ingestion budget
                pdf = make_digital_pdf_bytes([f"PG budget concurrent doc {idx}."])
                up = wc.post(
                    "/api/v1/documents",
                    files={"file": (f"pg_{idx}.pdf", pdf, "application/pdf")},
                    headers={"X-CSRF-Token": csrf},
                )
                wc.delete("/api/v1/sessions/current", headers={"X-CSRF-Token": csrf})
                return up.status_code, sid, csrf

        with ThreadPoolExecutor(max_workers=3) as pool:
            results = list(pool.map(_create_personal, range(3)))

        statuses = sorted(item[0] for item in results)
        # Exactly 2 uploads succeed against PostgreSQL global budget=2, 3rd hits 429 cleanly
        assert statuses == [201, 201, 429]

        # Direct helper sanity check across workers
        from backend.app.core.errors import RateLimitError

        try:
            consume_persistent_global_budget(
                app.state.db_session_factory,
                budget_key="global:ingestions",
                limit=2,
                window_seconds=3600,
                error_message="Exhausted",
            )
            raise AssertionError("Expected RateLimitError")
        except RateLimitError:
            pass
        del c_main, s_ids
    with app.state.db_engine.begin() as conn:  # type: ignore[attr-defined]
        conn.exec_driver_sql("DELETE FROM global_budget_windows")
