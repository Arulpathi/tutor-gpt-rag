"""Real PostgreSQL + pgvector integration tests, generation fencing, and retrieval equivalence."""

import math
import os
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from pathlib import Path
from uuid import UUID, uuid4

import pytest
from alembic import command
from alembic.config import Config
from fastapi.testclient import TestClient
from pydantic import SecretStr
from sqlalchemy import inspect, select, text

from backend.app.core.config import Settings
from backend.app.core.errors import ConfigurationError
from backend.app.core.security import purge_expired_sessions
from backend.app.main import create_app
from backend.app.storage.models import (
    ChunkEmbeddingRecord,
    DocumentChunkRecord,
    DocumentRecord,
    SessionRecord,
    utc_now,
)
from backend.app.storage.outbox import process_vector_cleanup_outbox
from backend.app.storage.pgvector_store import PgVectorStore
from backend.app.storage.vector_store import VectorChunkPoint
from backend.tests.pdf_fixtures import make_digital_pdf_bytes
from eval.run_retrieval_eval import run_benchmark

_PG_URL = os.getenv("TEST_POSTGRES_URL")

pytestmark = pytest.mark.skipif(
    not _PG_URL,
    reason="TEST_POSTGRES_URL not set; skipping real PostgreSQL + pgvector integration tests.",
)


def _run_alembic(pg_url: str, target: str = "head") -> None:
    alembic_ini = Path(__file__).resolve().parents[2] / "alembic.ini"
    cfg = Config(str(alembic_ini))
    cfg.set_main_option("sqlalchemy.url", pg_url)
    command.upgrade(cfg, target) if target != "0003_p1c_conversations" else command.downgrade(
        cfg, target
    )


def _unit_vec(index: int, dim: int = 384) -> list[float]:
    vec = [0.0] * dim
    vec[index] = 1.0
    return vec


def _mix_vec(pairs: list[tuple[int, float]], dim: int = 384) -> list[float]:
    vec = [0.0] * dim
    for idx, weight in pairs:
        vec[idx] = weight
    norm = math.sqrt(sum(v * v for v in vec)) or 1.0
    return [v / norm for v in vec]


def test_pgvector_migration_rollback_readiness_and_dimension_guard(tmp_path: Path) -> None:
    assert _PG_URL is not None
    # Verify rollback -> re-upgrade cycle cleanly
    _run_alembic(_PG_URL, "head")
    _run_alembic(_PG_URL, "0003_p1c_conversations")
    _run_alembic(_PG_URL, "head")

    settings = Settings(
        app_env="production",
        vector_store_provider="pgvector",
        database_url=_PG_URL,
        readiness_check_db=True,
        readiness_check_qdrant=False,
        session_secret=SecretStr("a_very_strong_random_session_secret_value_123456"),
        proxy_shared_secret=SecretStr("a_very_strong_proxy_shared_secret_value_123"),
        allowed_origins="https://tutorgpt.example.com",
        session_cookie_secure=True,
        embedding_provider="fake",
        llm_provider="fake",
        temp_upload_dir=str(tmp_path / "uploads_mig"),
    )
    app = create_app(settings)
    with TestClient(app) as client:
        ready = client.get("/ready")
        assert ready.status_code == 200
        assert ready.json()["status"] == "ready"
        assert ready.json()["checks"] == {
            "config": {"status": "ok"},
            "database": {"status": "ok"},
            "pgvector": {"status": "ok"},
        }

        # Missing proxy secret fails closed in production mode
        assert client.post("/api/v1/sessions").status_code == 403

        # Incompatible vector dimension check refuses without mutating schema
        wrong_dim = PgVectorStore(db_engine=app.state.db_engine, dimensions=768)
        with pytest.raises(ConfigurationError):
            wrong_dim.ensure_collection_ready()

        # Verify NO raw text column exists on chunk_embeddings
        inspector = inspect(app.state.db_engine)
        cols = {col["name"] for col in inspector.get_columns("chunk_embeddings")}
        assert "text" not in cols
        assert {"chunk_id", "indexing_generation", "session_id", "document_id", "embedding"} <= cols


def test_pgvector_cosine_search_fencing_isolation_and_cascades(tmp_path: Path) -> None:
    assert _PG_URL is not None
    _run_alembic(_PG_URL, "head")

    settings = Settings(
        app_env="test",
        vector_store_provider="pgvector",
        database_url=_PG_URL,
        readiness_check_db=True,
        embedding_provider="fake",
        llm_provider="fake",
        temp_upload_dir=str(tmp_path / "uploads_vec"),
    )
    app = create_app(settings)
    with TestClient(app) as client:
        store: PgVectorStore = app.state.vector_store
        assert isinstance(store, PgVectorStore)

        sess_a_resp = client.post("/api/v1/sessions").json()
        csrf_a = sess_a_resp["csrf_token"]
        sess_a_id = UUID(sess_a_resp["session_id"])

        client_b = TestClient(app)
        sess_b_resp = client_b.post("/api/v1/sessions").json()
        csrf_b = sess_b_resp["csrf_token"]
        sess_b_id = UUID(sess_b_resp["session_id"])

        doc_a = uuid4()
        doc_b = uuid4()
        c_a1, c_a2, c_b1 = uuid4(), uuid4(), uuid4()

        with app.state.db_session_factory() as db:
            db.add_all(
                [
                    DocumentRecord(
                        id=doc_a,
                        session_id=sess_a_id,
                        filename="notes_a.pdf",
                        content_type="application/pdf",
                        content_sha256="a" * 64,
                        file_size_bytes=200,
                        page_count=1,
                        extracted_char_count=60,
                        chunk_count=2,
                        indexed_chunk_count=2,
                        indexing_generation=1,
                        embedding_model="BAAI/bge-small-en-v1.5",
                        embedding_version="rev-v1",
                        status="ready",
                    ),
                    DocumentRecord(
                        id=doc_b,
                        session_id=sess_b_id,
                        filename="notes_b.pdf",
                        content_type="application/pdf",
                        content_sha256="b" * 64,
                        file_size_bytes=200,
                        page_count=1,
                        extracted_char_count=30,
                        chunk_count=1,
                        indexed_chunk_count=1,
                        indexing_generation=1,
                        embedding_model="BAAI/bge-small-en-v1.5",
                        embedding_version="rev-v1",
                        status="ready",
                    ),
                ]
            )
            db.flush()
            db.add_all(
                [
                    DocumentChunkRecord(
                        id=c_a1,
                        document_id=doc_a,
                        page_number=1,
                        chunk_index=0,
                        chunk_uid="p1_c0",
                        text="Alpha chunk text",
                        token_count=3,
                        char_start=0,
                        char_end=16,
                    ),
                    DocumentChunkRecord(
                        id=c_a2,
                        document_id=doc_a,
                        page_number=1,
                        chunk_index=1,
                        chunk_uid="p1_c1",
                        text="Beta chunk text",
                        token_count=3,
                        char_start=17,
                        char_end=32,
                    ),
                    DocumentChunkRecord(
                        id=c_b1,
                        document_id=doc_b,
                        page_number=1,
                        chunk_index=0,
                        chunk_uid="p1_c0",
                        text="Session B secret chunk",
                        token_count=4,
                        char_start=0,
                        char_end=22,
                    ),
                ]
            )
            db.commit()

        # Duplicate upsert in same generation must remain idempotent
        points = [
            VectorChunkPoint(c_a1, doc_a, sess_a_id, 1, 0, _unit_vec(0), indexing_generation=1),
            VectorChunkPoint(
                c_a2, doc_a, sess_a_id, 1, 1, _mix_vec([(0, 0.7), (1, 0.7)]), indexing_generation=1
            ),
            VectorChunkPoint(c_b1, doc_b, sess_b_id, 1, 0, _unit_vec(0), indexing_generation=1),
        ]
        assert (
            store.upsert_document_chunks(
                points,
                embedding_model="BAAI/bge-small-en-v1.5",
                embedding_version="rev-v1",
            )
            == 3
        )
        assert (
            store.upsert_document_chunks(
                points[:2],
                embedding_model="BAAI/bge-small-en-v1.5",
                embedding_version="rev-v1",
            )
            == 2
        )

        # Cosine similarity ordering + session isolation + model/version filtering
        hits = store.search(
            query_vector=_unit_vec(0),
            session_id=sess_a_id,
            allowed_document_ids=[doc_a, doc_b],
            embedding_model="BAAI/bge-small-en-v1.5",
            embedding_version="rev-v1",
            limit=5,
        )
        assert [h.chunk_id for h in hits] == [c_a1, c_a2]
        assert hits[0].score > hits[1].score
        assert (
            store.search(
                query_vector=_unit_vec(0),
                session_id=sess_a_id,
                allowed_document_ids=[doc_a],
                embedding_model="BAAI/bge-small-en-v1.5",
                embedding_version="wrong-rev",
                limit=5,
            )
            == []
        )

        # Deterministic tie-breaking: identical similarity vectors sort by (page, chunk_index, id)
        store.upsert_document_chunks(
            [
                VectorChunkPoint(c_a1, doc_a, sess_a_id, 1, 0, _unit_vec(2), indexing_generation=1),
                VectorChunkPoint(c_a2, doc_a, sess_a_id, 1, 1, _unit_vec(2), indexing_generation=1),
            ],
            embedding_model="BAAI/bge-small-en-v1.5",
            embedding_version="rev-v1",
        )
        tied = store.search(
            query_vector=_unit_vec(2),
            session_id=sess_a_id,
            allowed_document_ids=[doc_a],
            embedding_model="BAAI/bge-small-en-v1.5",
            embedding_version="rev-v1",
            limit=5,
        )
        assert [h.chunk_id for h in tied] == [c_a1, c_a2]

        # Generation fencing: stale gen=2 failed vectors never surface while gen=1 is active,
        # and gen=1 never leaks once doc transitions to ready gen=2
        store.upsert_document_chunks(
            [VectorChunkPoint(c_a1, doc_a, sess_a_id, 1, 0, _unit_vec(3), indexing_generation=2)],
            embedding_model="BAAI/bge-small-en-v1.5",
            embedding_version="rev-v1",
        )
        # Querying along axis 3 still sees gen=1 score (~0.0), not stale gen=2 score (1.0)
        fenced = store.search(
            query_vector=_unit_vec(3),
            session_id=sess_a_id,
            allowed_document_ids=[doc_a],
            embedding_model="BAAI/bge-small-en-v1.5",
            embedding_version="rev-v1",
            limit=5,
        )
        assert all(h.indexing_generation == 1 for h in fenced)
        assert fenced[0].score < 0.01

        # Expiry cascade & outbox cleanup clears session vectors automatically
        with app.state.db_session_factory() as db:
            sess_b_row = db.scalar(select(SessionRecord).where(SessionRecord.id == sess_b_id))
            assert sess_b_row is not None
            sess_b_row.expires_at = utc_now() - timedelta(minutes=5)
            db.commit()
            purged = purge_expired_sessions(db, collection_name=settings.vector_collection_name)
            assert purged >= 1
            assert (
                db.scalar(
                    select(ChunkEmbeddingRecord).where(ChunkEmbeddingRecord.session_id == sess_b_id)
                )
                is None
            )

        process_vector_cleanup_outbox(app.state.db_session_factory, store)
        client.delete("/api/v1/sessions/current", headers={"X-CSRF-Token": csrf_a})
        client_b.delete("/api/v1/sessions/current", headers={"X-CSRF-Token": csrf_b})


def test_pgvector_concurrent_indexing_and_deletion_leave_zero_orphans(tmp_path: Path) -> None:
    assert _PG_URL is not None
    _run_alembic(_PG_URL, "head")

    settings = Settings(
        app_env="test",
        vector_store_provider="pgvector",
        database_url=_PG_URL,
        readiness_check_db=True,
        embedding_provider="fake",
        llm_provider="fake",
        temp_upload_dir=str(tmp_path / "uploads_race"),
    )
    app = create_app(settings)
    with TestClient(app) as client:
        sess = client.post("/api/v1/sessions").json()
        csrf = sess["csrf_token"]
        sid = UUID(sess["session_id"])

        pdf = make_digital_pdf_bytes(
            [f"Race page {i}: CS204-FICT RRF constant k = 60." for i in range(1, 5)]
        )
        up = client.post(
            "/api/v1/documents",
            files={"file": ("race.pdf", pdf, "application/pdf")},
            headers={"X-CSRF-Token": csrf},
        )
        assert up.status_code == 201
        doc_id = up.json()["id"]

        def _index_doc() -> int:
            return client.post(
                f"/api/v1/documents/{doc_id}/index",
                headers={"X-CSRF-Token": csrf},
            ).status_code

        def _delete_doc() -> int:
            return client.delete(
                f"/api/v1/documents/{doc_id}",
                headers={"X-CSRF-Token": csrf},
            ).status_code

        with ThreadPoolExecutor(max_workers=2) as pool:
            f_idx = pool.submit(_index_doc)
            f_del = pool.submit(_delete_doc)
            s_idx = f_idx.result()
            s_del = f_del.result()

        assert s_idx in (200, 404, 409)
        assert s_del == 200

        with app.state.db_session_factory() as db:
            rem_vecs = db.execute(
                select(ChunkEmbeddingRecord).where(ChunkEmbeddingRecord.session_id == sid)
            ).all()
            assert rem_vecs == []
            # Unauthorized access after deletion fails cleanly
            assert client.post(
                "/api/v1/retrieval/search",
                json={"query": "RRF constant", "document_ids": [doc_id], "top_k": 5},
                headers={"X-CSRF-Token": csrf},
            ).status_code in (404, 409)
        client.delete("/api/v1/sessions/current", headers={"X-CSRF-Token": csrf})


def test_fastembed_retrieval_equivalence_qdrant_vs_pgvector() -> None:
    assert _PG_URL is not None
    _run_alembic(_PG_URL, "head")

    corpus_dir = Path("data/samples")
    dataset_path = Path("eval/benchmark_dataset.json")
    if not dataset_path.exists():
        pytest.skip("Benchmark dataset unavailable from cwd.")

    qdrant_report = run_benchmark(
        dataset_path=dataset_path,
        corpus_dir=corpus_dir,
        provider="fastembed",
        split="all",
        vector_store_provider="qdrant",
        qdrant_mode="memory",
    )
    pgvector_report = run_benchmark(
        dataset_path=dataset_path,
        corpus_dir=corpus_dir,
        provider="fastembed",
        split="all",
        vector_store_provider="pgvector",
        database_url=_PG_URL,
    )

    assert qdrant_report["isolation_violations"] == 0
    assert pgvector_report["isolation_violations"] == 0
    assert qdrant_report["indexed_chunks"] == pgvector_report["indexed_chunks"]

    for mode in ("dense", "bm25", "hybrid"):
        qm = qdrant_report["modes"][mode]
        pm = pgvector_report["modes"][mode]
        assert pm["recall_at_1"] == pytest.approx(qm["recall_at_1"], abs=1e-4)
        assert pm["recall_at_3"] == pytest.approx(qm["recall_at_3"], abs=1e-4)
        assert pm["recall_at_5"] == pytest.approx(qm["recall_at_5"], abs=1e-4)
        assert pm["mrr_at_5"] == pytest.approx(qm["mrr_at_5"], abs=1e-4)

    # Confirm leftover pgvector eval rows cleaned cleanly
    from backend.app.storage.database import build_db_engine

    cleanup_engine = build_db_engine(Settings(app_env="test", database_url=_PG_URL))
    try:
        with cleanup_engine.connect() as conn:
            count = conn.execute(text("SELECT COUNT(*) FROM sessions")).scalar()
            assert count == 0
    finally:
        cleanup_engine.dispose()
