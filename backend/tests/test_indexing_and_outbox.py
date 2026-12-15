"""Tests for document indexing lifecycle, outbox cleanup, deletion races, and recovery."""

from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from pathlib import Path
from uuid import UUID, uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from backend.app.core.config import Settings
from backend.app.core.errors import DependencyUnavailableError
from backend.app.core.security import purge_expired_sessions, recover_stale_documents
from backend.app.main import create_app
from backend.app.storage.database import Base
from backend.app.storage.models import DocumentRecord, SessionRecord, VectorCleanupOutbox, utc_now
from backend.app.storage.outbox import process_vector_cleanup_outbox
from backend.app.storage.vector_store import VectorChunkPoint
from backend.tests.pdf_fixtures import make_digital_pdf_bytes


def _build_index_app(tmp_path: Path, **overrides: object):
    db_path = tmp_path / f"index_{uuid4().hex[:8]}.db"
    settings = Settings(
        app_env="test",
        database_url=f"sqlite:///{db_path}",
        embedding_provider="fake",
        qdrant_mode="memory",
        qdrant_collection="test_index_chunks",
        temp_upload_dir=str(tmp_path / "uploads"),
        **overrides,
    )
    app = create_app(settings)
    Base.metadata.create_all(bind=app.state.db_engine)
    return app


def test_indexing_lifecycle_and_idempotent_retry(tmp_path: Path) -> None:
    app = _build_index_app(tmp_path)
    with TestClient(app) as client:
        sess = client.post("/api/v1/sessions")
        assert sess.status_code == 201
        csrf = sess.json()["csrf_token"]

        pdf = make_digital_pdf_bytes(
            [
                "CS204-FICT covers Reciprocal Rank Fusion and BAAI/bge-small-en-v1.5 embeddings.",
                "Page two describes vector_cleanup_outbox eventual consistency.",
            ]
        )
        up = client.post(
            "/api/v1/documents",
            files={"file": ("notes.pdf", pdf, "application/pdf")},
            headers={"X-CSRF-Token": csrf},
        )
        assert up.status_code == 201
        assert up.json()["status"] == "parsed"
        doc_id = up.json()["id"]

        # Index parsed -> ready
        idx = client.post(f"/api/v1/documents/{doc_id}/index", headers={"X-CSRF-Token": csrf})
        assert idx.status_code == 200
        body = idx.json()
        assert body["status"] == "ready"
        assert body["failure_stage"] is None
        assert body["indexed_chunk_count"] == body["chunk_count"]
        assert body["indexed_chunk_count"] >= 2
        assert body["embedding_model"] == "BAAI/bge-small-en-v1.5"
        assert body["indexed_at"] is not None

        # Idempotent retry skips re-upsert when metadata matches
        called = False
        orig_upsert = app.state.vector_store.upsert_document_chunks

        def _spy_upsert(*args, **kwargs):
            nonlocal called
            called = True
            return orig_upsert(*args, **kwargs)

        app.state.vector_store.upsert_document_chunks = _spy_upsert
        idx_repeat = client.post(
            f"/api/v1/documents/{doc_id}/index", headers={"X-CSRF-Token": csrf}
        )
        assert idx_repeat.status_code == 200
        assert idx_repeat.json()["status"] == "ready"
        assert called is False


def test_partial_upsert_failure_marks_failed_and_recovers_on_retry(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    app = _build_index_app(tmp_path)
    with TestClient(app) as client:
        sess = client.post("/api/v1/sessions")
        csrf = sess.json()["csrf_token"]
        pdf = make_digital_pdf_bytes(["Indexing failure recovery test content."])
        up = client.post(
            "/api/v1/documents",
            files={"file": ("partial.pdf", pdf, "application/pdf")},
            headers={"X-CSRF-Token": csrf},
        )
        doc_id = up.json()["id"]

        orig_upsert = app.state.vector_store.upsert_document_chunks

        # Force partial upsert count mismatch (0 != 1)
        monkeypatch.setattr(
            app.state.vector_store,
            "upsert_document_chunks",
            lambda *_a, **_kw: 0,
        )
        fail_resp = client.post(f"/api/v1/documents/{doc_id}/index", headers={"X-CSRF-Token": csrf})
        assert fail_resp.status_code == 500
        assert fail_resp.json()["error_code"] == "INDEXING_FAILED"

        doc_state = client.get(f"/api/v1/documents/{doc_id}").json()
        assert doc_state["status"] == "failed"
        assert doc_state["failure_stage"] == "indexing"

        # Restore working upsert and retry succeeds cleanly
        monkeypatch.setattr(app.state.vector_store, "upsert_document_chunks", orig_upsert)
        retry_resp = client.post(
            f"/api/v1/documents/{doc_id}/index", headers={"X-CSRF-Token": csrf}
        )
        assert retry_resp.status_code == 200
        assert retry_resp.json()["status"] == "ready"


def test_qdrant_failure_during_delete_queues_outbox_and_recovers(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    app = _build_index_app(tmp_path)
    with TestClient(app) as client:
        sess = client.post("/api/v1/sessions")
        csrf = sess.json()["csrf_token"]
        session_uuid = UUID(sess.json()["session_id"])

        pdf = make_digital_pdf_bytes(["Vector cleanup outbox recovery test text."])
        up = client.post(
            "/api/v1/documents",
            files={"file": ("outbox.pdf", pdf, "application/pdf")},
            headers={"X-CSRF-Token": csrf},
        )
        doc_id = up.json()["id"]
        assert (
            client.post(
                f"/api/v1/documents/{doc_id}/index", headers={"X-CSRF-Token": csrf}
            ).status_code
            == 200
        )

        # Simulate Qdrant unavailable when delete is invoked; catch DependencyUnavailableError
        orig_delete_doc = app.state.vector_store.delete_document_vectors

        def _failing_delete(**_kwargs):
            raise DependencyUnavailableError("Qdrant down temporarily")

        monkeypatch.setattr(app.state.vector_store, "delete_document_vectors", _failing_delete)
        del_resp = client.delete(f"/api/v1/documents/{doc_id}", headers={"X-CSRF-Token": csrf})
        # Outbox enqueue + PG delete succeeded inside txn; inline outbox leaves retry row
        assert del_resp.status_code == 200

        with app.state.db_session_factory() as db:
            outbox_row = db.scalar(
                select(VectorCleanupOutbox).where(VectorCleanupOutbox.document_id == UUID(doc_id))
            )
            assert outbox_row is not None
            assert outbox_row.attempts == 1
            assert outbox_row.last_error == "DependencyUnavailableError"

        # Even before outbox finishes, search returns 409 because PG is authoritative
        search_resp = client.post(
            "/api/v1/retrieval/search",
            json={"query": "Vector cleanup outbox", "retrieval_mode": "dense"},
            headers={"X-CSRF-Token": csrf},
        )
        assert search_resp.status_code == 409

        # Restore Qdrant and run reconciler ignoring backoff
        monkeypatch.setattr(app.state.vector_store, "delete_document_vectors", orig_delete_doc)
        drained = process_vector_cleanup_outbox(
            app.state.db_session_factory,
            app.state.vector_store,
            ignore_backoff=True,
        )
        assert drained == 1

        with app.state.db_session_factory() as db:
            assert (
                db.scalar(
                    select(VectorCleanupOutbox).where(
                        VectorCleanupOutbox.document_id == UUID(doc_id)
                    )
                )
                is None
            )

        assert (
            app.state.vector_store.search(
                query_vector=app.state.embedding_provider.embed_query("outbox recovery"),
                session_id=session_uuid,
                allowed_document_ids=[UUID(doc_id)],
                limit=5,
            )
            == []
        )


def test_stale_qdrant_point_rejected_by_postgres_revalidation(tmp_path: Path) -> None:
    app = _build_index_app(tmp_path)
    with TestClient(app) as client:
        sess = client.post("/api/v1/sessions")
        csrf = sess.json()["csrf_token"]
        session_uuid = UUID(sess.json()["session_id"])

        pdf = make_digital_pdf_bytes(["Valid ready document evidence text about BM25."])
        up = client.post(
            "/api/v1/documents",
            files={"file": ("ready.pdf", pdf, "application/pdf")},
            headers={"X-CSRF-Token": csrf},
        )
        ready_doc_id = UUID(up.json()["id"])
        assert (
            client.post(
                f"/api/v1/documents/{ready_doc_id}/index", headers={"X-CSRF-Token": csrf}
            ).status_code
            == 200
        )

        # Inject a dangling orphan vector point in Qdrant claiming to belong to ready_doc_id
        orphan_chunk_id = uuid4()
        app.state.vector_store.upsert_document_chunks(
            [
                VectorChunkPoint(
                    chunk_id=orphan_chunk_id,
                    document_id=ready_doc_id,
                    session_id=session_uuid,
                    page_number=99,
                    chunk_index=99,
                    vector=app.state.embedding_provider.embed_query("Valid ready document BM25"),
                )
            ],
            embedding_model="BAAI/bge-small-en-v1.5",
            embedding_version="stale-orphan",
        )

        resp = client.post(
            "/api/v1/retrieval/search",
            json={"query": "Valid ready document BM25", "retrieval_mode": "dense", "top_k": 5},
            headers={"X-CSRF-Token": csrf},
        )
        assert resp.status_code == 200
        returned_chunk_ids = {UUID(item["chunk_id"]) for item in resp.json()["results"]}
        assert orphan_chunk_id not in returned_chunk_ids
        assert len(returned_chunk_ids) == 1


def test_stale_indexing_recovery_and_expired_session_vector_cleanup(tmp_path: Path) -> None:
    app = _build_index_app(tmp_path)
    with TestClient(app) as client:
        sess = client.post("/api/v1/sessions")
        csrf = sess.json()["csrf_token"]
        session_uuid = UUID(sess.json()["session_id"])

        pdf = make_digital_pdf_bytes(["Session expiry vector cleanup page."])
        up = client.post(
            "/api/v1/documents",
            files={"file": ("expire_vec.pdf", pdf, "application/pdf")},
            headers={"X-CSRF-Token": csrf},
        )
        doc_id = UUID(up.json()["id"])
        assert (
            client.post(
                f"/api/v1/documents/{doc_id}/index", headers={"X-CSRF-Token": csrf}
            ).status_code
            == 200
        )

        # Mark another doc stale in indexing state and verify recovery
        with app.state.db_session_factory() as db:
            doc = db.scalar(select(DocumentRecord).where(DocumentRecord.id == doc_id))
            assert doc is not None
            doc.status = "indexing"
            doc.updated_at = utc_now() - timedelta(minutes=10)
            db.commit()

            recovered = recover_stale_documents(
                db,
                stale_after_seconds=60,
                collection_name="test_index_chunks",
            )
            assert recovered == 1
            refreshed = db.scalar(select(DocumentRecord).where(DocumentRecord.id == doc_id))
            assert refreshed is not None
            assert refreshed.status == "failed"
            assert refreshed.failure_stage == "indexing"
            assert refreshed.error_code == "INTERRUPTED_INDEXING"

        # Now expire session and verify purge + vector cleanup
        with app.state.db_session_factory() as db:
            sess_row = db.scalar(select(SessionRecord).where(SessionRecord.id == session_uuid))
            assert sess_row is not None
            sess_row.expires_at = utc_now() - timedelta(minutes=1)
            db.commit()
            purged = purge_expired_sessions(
                db,
                collection_name="test_index_chunks",
                bm25_cache=app.state.bm25_cache,
            )
            assert purged == 1

        process_vector_cleanup_outbox(app.state.db_session_factory, app.state.vector_store)
        assert (
            app.state.vector_store.search(
                query_vector=app.state.embedding_provider.embed_query("cleanup"),
                session_id=session_uuid,
                allowed_document_ids=[doc_id],
                limit=5,
            )
            == []
        )


def test_cross_session_index_forbidden_and_indexing_deletion_race(tmp_path: Path) -> None:
    app = _build_index_app(tmp_path)
    with TestClient(app) as client_a, TestClient(app) as client_b:
        sa = client_a.post("/api/v1/sessions")
        sb = client_b.post("/api/v1/sessions")
        csrf_a = sa.json()["csrf_token"]
        csrf_b = sb.json()["csrf_token"]

        pdf = make_digital_pdf_bytes(["Owner-only indexing check."])
        up = client_a.post(
            "/api/v1/documents",
            files={"file": ("owner.pdf", pdf, "application/pdf")},
            headers={"X-CSRF-Token": csrf_a},
        )
        doc_id = up.json()["id"]

        cross_idx = client_b.post(
            f"/api/v1/documents/{doc_id}/index", headers={"X-CSRF-Token": csrf_b}
        )
        assert cross_idx.status_code == 404

        # Simulate concurrent deletion mid-indexing without tearing down app lifespan
        orig_embed = app.state.embedding_provider.embed_passages

        def _slow_embed_with_concurrent_delete(texts):
            client_a.delete(f"/api/v1/documents/{doc_id}", headers={"X-CSRF-Token": csrf_a})
            return orig_embed(texts)

        app.state.embedding_provider.embed_passages = _slow_embed_with_concurrent_delete
        race_resp = client_a.post(
            f"/api/v1/documents/{doc_id}/index", headers={"X-CSRF-Token": csrf_a}
        )
        assert race_resp.status_code == 404
        assert client_a.get(f"/api/v1/documents/{doc_id}").status_code == 404


def test_concurrent_duplicate_indexing_returns_conflict(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import threading

    app = _build_index_app(tmp_path, max_concurrent_indexing=4)
    with TestClient(app) as client:
        sess = client.post("/api/v1/sessions")
        csrf = sess.json()["csrf_token"]
        cookies = dict(client.cookies)
        pdf = make_digital_pdf_bytes(["Concurrent duplicate indexing conflict test."])
        up = client.post(
            "/api/v1/documents",
            files={"file": ("conc_idx.pdf", pdf, "application/pdf")},
            headers={"X-CSRF-Token": csrf},
        )
        doc_id = up.json()["id"]

        orig_embed = app.state.embedding_provider.embed_passages
        entered_embed = threading.Event()
        allow_finish = threading.Event()

        def _coordinated_embed(texts):
            entered_embed.set()
            allow_finish.wait(timeout=5.0)
            return orig_embed(texts)

        monkeypatch.setattr(app.state.embedding_provider, "embed_passages", _coordinated_embed)

        def _post_index(wait_for_first: bool) -> int:
            if wait_for_first:
                assert entered_embed.wait(timeout=5.0)
            wc = TestClient(app)
            for ck, cv in cookies.items():
                wc.cookies.set(ck, cv)
            try:
                return wc.post(
                    f"/api/v1/documents/{doc_id}/index",
                    headers={"X-CSRF-Token": csrf},
                ).status_code
            finally:
                if wait_for_first:
                    allow_finish.set()

        with ThreadPoolExecutor(max_workers=2) as pool:
            f1 = pool.submit(_post_index, False)
            f2 = pool.submit(_post_index, True)
            statuses = sorted([f1.result(), f2.result()])
        assert statuses == [200, 409]


def test_delayed_failed_outbox_cleanup_never_deletes_retried_generation(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    app = _build_index_app(tmp_path)
    with TestClient(app) as client:
        sess = client.post("/api/v1/sessions")
        csrf = sess.json()["csrf_token"]
        session_uuid = UUID(sess.json()["session_id"])

        pdf = make_digital_pdf_bytes(["Generation-fenced vector cleanup preserves retried chunks."])
        up = client.post(
            "/api/v1/documents",
            files={"file": ("gen_fence.pdf", pdf, "application/pdf")},
            headers={"X-CSRF-Token": csrf},
        )
        doc_id = up.json()["id"]

        orig_upsert = app.state.vector_store.upsert_document_chunks
        orig_delete = app.state.vector_store.delete_document_vectors

        # Attempt 1: partial upsert fails AND cleanup temporarily fails (queued in outbox for gen=1)
        monkeypatch.setattr(app.state.vector_store, "upsert_document_chunks", lambda *_a, **_kw: 0)
        monkeypatch.setattr(
            app.state.vector_store,
            "delete_document_vectors",
            lambda **_kw: (_ for _ in ()).throw(DependencyUnavailableError("qdrant down")),
        )
        fail_resp = client.post(f"/api/v1/documents/{doc_id}/index", headers={"X-CSRF-Token": csrf})
        assert fail_resp.status_code == 500

        with app.state.db_session_factory() as db:
            outbox_gen1 = db.scalar(
                select(VectorCleanupOutbox).where(VectorCleanupOutbox.document_id == UUID(doc_id))
            )
            assert outbox_gen1 is not None
            assert outbox_gen1.indexing_generation == 1

        # Attempt 2: Qdrant upsert works while Attempt 1 cleanup is STILL pending in outbox
        monkeypatch.setattr(app.state.vector_store, "upsert_document_chunks", orig_upsert)
        retry_resp = client.post(
            f"/api/v1/documents/{doc_id}/index", headers={"X-CSRF-Token": csrf}
        )
        assert retry_resp.status_code == 200
        assert retry_resp.json()["status"] == "ready"

        # Now restore delete and run delayed Attempt 1 cleanup outbox!
        monkeypatch.setattr(app.state.vector_store, "delete_document_vectors", orig_delete)
        drained = process_vector_cleanup_outbox(
            app.state.db_session_factory,
            app.state.vector_store,
            ignore_backoff=True,
        )
        assert drained >= 1

        # Generation 2 vectors and search MUST remain completely intact!
        search_resp = client.post(
            "/api/v1/retrieval/search",
            json={"query": "Generation-fenced vector cleanup", "retrieval_mode": "dense"},
            headers={"X-CSRF-Token": csrf},
        )
        assert search_resp.status_code == 200
        results = search_resp.json()["results"]
        assert len(results) == 1
        assert results[0]["document_id"] == doc_id

        with app.state.db_session_factory() as db:
            doc = db.scalar(select(DocumentRecord).where(DocumentRecord.id == UUID(doc_id)))
            assert doc is not None
            assert doc.indexing_generation == 2
        assert (
            len(
                app.state.vector_store.search(
                    query_vector=app.state.embedding_provider.embed_query("Generation-fenced"),
                    session_id=session_uuid,
                    allowed_document_ids=[UUID(doc_id)],
                    limit=5,
                )
            )
            == 1
        )


def test_indexing_timeout_cancels_late_upsert_and_allows_clean_retry(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import threading
    import time

    app = _build_index_app(tmp_path, indexing_timeout_seconds=5)
    # Override timeout tight for test after Settings validation (min Settings field is 5s)
    app.state.settings.indexing_timeout_seconds = 0.15  # type: ignore[assignment]

    with TestClient(app) as client:
        sess = client.post("/api/v1/sessions")
        csrf = sess.json()["csrf_token"]
        pdf = make_digital_pdf_bytes(["Timeout and late write fencing test text."])
        up = client.post(
            "/api/v1/documents",
            files={"file": ("timeout_idx.pdf", pdf, "application/pdf")},
            headers={"X-CSRF-Token": csrf},
        )
        doc_id = up.json()["id"]

        orig_embed = app.state.embedding_provider.embed_passages
        late_finish = threading.Event()

        def _slow_embed(texts):
            time.sleep(0.35)
            try:
                return orig_embed(texts)
            finally:
                late_finish.set()

        monkeypatch.setattr(app.state.embedding_provider, "embed_passages", _slow_embed)
        resp = client.post(f"/api/v1/documents/{doc_id}/index", headers={"X-CSRF-Token": csrf})
        assert resp.status_code == 504
        assert resp.json()["error_code"] == "INDEXING_TIMEOUT"
        assert late_finish.wait(timeout=2.0)

        doc_state = client.get(f"/api/v1/documents/{doc_id}").json()
        assert doc_state["status"] == "failed"
        assert doc_state["failure_stage"] == "indexing"

        # Restore speed and retry succeeds cleanly on generation 2
        monkeypatch.setattr(app.state.embedding_provider, "embed_passages", orig_embed)
        retry = client.post(f"/api/v1/documents/{doc_id}/index", headers={"X-CSRF-Token": csrf})
        assert retry.status_code == 200
        assert retry.json()["status"] == "ready"


def test_incompatible_embedding_version_document_rejected_on_search(tmp_path: Path) -> None:
    app = _build_index_app(tmp_path)
    with TestClient(app) as client:
        sess = client.post("/api/v1/sessions")
        csrf = sess.json()["csrf_token"]
        pdf = make_digital_pdf_bytes(["Version compatibility check content."])
        up = client.post(
            "/api/v1/documents",
            files={"file": ("ver.pdf", pdf, "application/pdf")},
            headers={"X-CSRF-Token": csrf},
        )
        doc_id = up.json()["id"]
        assert (
            client.post(
                f"/api/v1/documents/{doc_id}/index", headers={"X-CSRF-Token": csrf}
            ).status_code
            == 200
        )

        # Simulate active provider upgrading to a new model version
        app.state.embedding_provider.model_version = "fake-v2-incompatible"
        mismatch = client.post(
            "/api/v1/retrieval/search",
            json={
                "query": "compatibility",
                "document_ids": [doc_id],
                "retrieval_mode": "dense",
            },
            headers={"X-CSRF-Token": csrf},
        )
        assert mismatch.status_code == 409
        assert mismatch.json()["error_code"] == "EMBEDDING_VERSION_MISMATCH"
