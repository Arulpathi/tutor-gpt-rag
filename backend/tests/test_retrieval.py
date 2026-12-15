"""Tests for BM25 lexical retrieval, RRF fusion, retrieval validation, and isolation."""

from pathlib import Path
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient

from backend.app.core.config import Settings
from backend.app.core.errors import DependencyUnavailableError
from backend.app.main import create_app
from backend.app.rag.bm25 import (
    BM25CorpusEntry,
    BM25Index,
    BM25SearchHit,
    SessionBM25Cache,
    tokenize_lexical,
)
from backend.app.rag.rrf import fuse_rrf
from backend.app.storage.database import Base
from backend.app.storage.vector_store import VectorSearchHit
from backend.tests.pdf_fixtures import make_digital_pdf_bytes


def _build_retrieval_app(tmp_path: Path, **overrides: object):
    db_path = tmp_path / f"ret_{uuid4().hex[:8]}.db"
    settings = Settings(
        app_env="test",
        database_url=f"sqlite:///{db_path}",
        embedding_provider="fake",
        qdrant_mode="memory",
        qdrant_collection="test_ret_chunks",
        temp_upload_dir=str(tmp_path / "uploads"),
        **overrides,
    )
    app = create_app(settings)
    Base.metadata.create_all(bind=app.state.db_engine)
    return app


def test_bm25_tokenization_preserves_codes_and_lru_cache_eviction() -> None:
    tokens = tokenize_lexical("CS204-FICT raises ERR_TOKEN_BUDGET on v1.5 config.")
    assert "cs204-fict" in tokens
    assert "cs204" in tokens
    assert "fict" in tokens
    assert "err_token_budget" in tokens
    assert "v1.5" in tokens

    doc_id = uuid4()
    c1, c2, c3 = uuid4(), uuid4(), uuid4()
    idx = BM25Index(
        [
            BM25CorpusEntry(c1, doc_id, 1, 0, "CS204-FICT covers Reciprocal Rank Fusion k = 60."),
            BM25CorpusEntry(
                c2, doc_id, 2, 1, "Syllabus prerequisites list CS101-FICT and LAB-204B."
            ),
            BM25CorpusEntry(c3, doc_id, 3, 2, "Unrelated general philosophy essay."),
        ]
    )
    hits = idx.search("ERR_MISSING_NOTHING CS204-FICT", allowed_document_ids={doc_id}, limit=5)
    assert hits[0].chunk_id == c1
    assert c3 not in [h.chunk_id for h in hits]

    cache = SessionBM25Cache(max_cached_sessions=2, max_chunks_per_session=10)
    s1, s2, s3 = uuid4(), uuid4(), uuid4()
    vk = ((str(doc_id), "2026-01-01T00:00:00+00:00", 2),)
    cache.put(s1, version_key=vk, entries=[])
    cache.put(s2, version_key=vk, entries=[])
    cache.put(s3, version_key=vk, entries=[])
    assert cache.cached_session_count == 2
    assert cache.get_if_fresh(s1, version_key=vk) is None
    cache.invalidate_session(s2)
    assert cache.get_if_fresh(s2, version_key=vk) is None


def test_rrf_math_dedup_missing_contribution_and_deterministic_tie_breaking() -> None:
    doc_id = uuid4()
    a, b, c = uuid4(), uuid4(), uuid4()

    dense = [
        VectorSearchHit(a, doc_id, 1, 0, 0.91),
        VectorSearchHit(a, doc_id, 1, 0, 0.50),  # duplicate chunk_id must be ignored after 1st rank
        VectorSearchHit(b, doc_id, 1, 1, 0.85),
    ]
    bm25 = [
        BM25SearchHit(c, doc_id, 2, 2, 9.5),
        BM25SearchHit(b, doc_id, 1, 1, 7.2),
    ]

    fused = fuse_rrf(dense, bm25, rrf_k=60, top_k=5)
    by_id = {cand.chunk_id: cand for cand in fused}

    # Chunk B appears in dense rank 2 and bm25 rank 2 => highest fused score
    assert fused[0].chunk_id == b
    assert by_id[b].rrf_score == pytest.approx(1 / 62 + 1 / 62)
    assert by_id[b].dense_rank == 2
    assert by_id[b].bm25_rank == 2

    # Chunk A (dense rank 1 only) & C (bm25 rank 1 only) tie at 1/61 -> tie-break by page asc
    assert by_id[a].rrf_score == pytest.approx(1 / 61)
    assert by_id[a].bm25_rank is None
    assert by_id[c].rrf_score == pytest.approx(1 / 61)
    assert by_id[c].dense_rank is None
    assert fused[1].chunk_id == a
    assert fused[2].chunk_id == c


def test_retrieval_modes_validation_isolation_and_dependency_timeout(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    app = _build_retrieval_app(tmp_path)
    with TestClient(app) as client_a, TestClient(app) as client_b:
        sa = client_a.post("/api/v1/sessions").json()
        sb = client_b.post("/api/v1/sessions").json()
        csrf_a, csrf_b = sa["csrf_token"], sb["csrf_token"]

        # Unindexed session receives explicit 409 NO_INDEXED_DOCUMENTS
        empty_search = client_a.post(
            "/api/v1/retrieval/search",
            json={"query": "CS204-FICT", "retrieval_mode": "hybrid"},
            headers={"X-CSRF-Token": csrf_a},
        )
        assert empty_search.status_code == 409
        assert empty_search.json()["error_code"] == "NO_INDEXED_DOCUMENTS"

        pdf_a = make_digital_pdf_bytes(
            [
                "CS204-FICT hybrid retrieval reserves 250 milliseconds latency budget.",
                "Table 2.1 shows ERR_TOKEN_BUDGET handling on page 2.",
            ]
        )
        pdf_unindexed = make_digital_pdf_bytes(["Uploaded parsed-only doc not indexed yet."])
        pdf_b = make_digital_pdf_bytes(["Session B confidential secret passphrase ZEBRA-999."])

        up_a1 = client_a.post(
            "/api/v1/documents",
            files={"file": ("cs204.pdf", pdf_a, "application/pdf")},
            headers={"X-CSRF-Token": csrf_a},
        ).json()
        up_a2 = client_a.post(
            "/api/v1/documents",
            files={"file": ("unindexed.pdf", pdf_unindexed, "application/pdf")},
            headers={"X-CSRF-Token": csrf_a},
        ).json()
        up_b = client_b.post(
            "/api/v1/documents",
            files={"file": ("secret_b.pdf", pdf_b, "application/pdf")},
            headers={"X-CSRF-Token": csrf_b},
        ).json()

        assert (
            client_a.post(
                f"/api/v1/documents/{up_a1['id']}/index", headers={"X-CSRF-Token": csrf_a}
            ).status_code
            == 200
        )
        assert (
            client_b.post(
                f"/api/v1/documents/{up_b['id']}/index", headers={"X-CSRF-Token": csrf_b}
            ).status_code
            == 200
        )

        # Filtering to parsed-only unindexed document returns 409 DOCUMENT_NOT_READY
        not_ready = client_a.post(
            "/api/v1/retrieval/search",
            json={
                "query": "not indexed",
                "document_ids": [up_a2["id"]],
                "retrieval_mode": "hybrid",
            },
            headers={"X-CSRF-Token": csrf_a},
        )
        assert not_ready.status_code == 409
        assert not_ready.json()["error_code"] == "DOCUMENT_NOT_READY"

        # Unauthorized document_ids filter owned by session B returns 404 without leaking existence
        cross_filter = client_a.post(
            "/api/v1/retrieval/search",
            json={"query": "ZEBRA-999", "document_ids": [up_b["id"]], "retrieval_mode": "hybrid"},
            headers={"X-CSRF-Token": csrf_a},
        )
        assert cross_filter.status_code == 404

        # Dense, BM25, and Hybrid search return canonical PG evidence for session A
        for mode in ("dense", "bm25", "hybrid"):
            resp = client_a.post(
                "/api/v1/retrieval/search",
                json={"query": "250 milliseconds CS204-FICT", "retrieval_mode": mode, "top_k": 5},
                headers={"X-CSRF-Token": csrf_a},
            )
            assert resp.status_code == 200
            data = resp.json()
            assert data["retrieval_mode"] == mode
            assert data["retrieval_latency_ms"] >= 0.0
            assert len(data["results"]) >= 1
            top = data["results"][0]
            assert top["document_id"] == up_a1["id"]
            assert top["filename"] == "cs204.pdf"
            assert top["page_number"] == 1
            assert top["char_end"] > top["char_start"]
            assert "ZEBRA-999" not in str(data["results"])

        # Request validation: empty query and top_k > 20 fail cleanly with 422
        assert (
            client_a.post(
                "/api/v1/retrieval/search",
                json={"query": "   ", "retrieval_mode": "hybrid"},
                headers={"X-CSRF-Token": csrf_a},
            ).status_code
            == 422
        )
        assert (
            client_a.post(
                "/api/v1/retrieval/search",
                json={"query": "test", "top_k": 50},
                headers={"X-CSRF-Token": csrf_a},
            ).status_code
            == 422
        )

        # Dependency outage / timeout propagates safely as 503
        monkeypatch.setattr(
            app.state.vector_store,
            "search",
            lambda **_kwargs: (_ for _ in ()).throw(DependencyUnavailableError("Qdrant timeout")),
        )
        outage = client_a.post(
            "/api/v1/retrieval/search",
            json={"query": "CS204-FICT", "retrieval_mode": "hybrid"},
            headers={"X-CSRF-Token": csrf_a},
        )
        assert outage.status_code == 503


def test_session_expiration_during_final_retrieval_revalidation_rejected(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from datetime import timedelta
    from uuid import UUID

    from sqlalchemy import select

    from backend.app.storage.models import SessionRecord, utc_now

    app = _build_retrieval_app(tmp_path)
    with TestClient(app) as client:
        sess = client.post("/api/v1/sessions").json()
        csrf = sess["csrf_token"]
        session_uuid = UUID(sess["session_id"])

        pdf = make_digital_pdf_bytes(["Session expiration mid-retrieval check."])
        up = client.post(
            "/api/v1/documents",
            files={"file": ("exp_mid.pdf", pdf, "application/pdf")},
            headers={"X-CSRF-Token": csrf},
        ).json()
        assert (
            client.post(
                f"/api/v1/documents/{up['id']}/index",
                headers={"X-CSRF-Token": csrf},
            ).status_code
            == 200
        )

        orig_search = app.state.vector_store.search

        def _expire_session_mid_search(**kwargs):
            hits = orig_search(**kwargs)
            with app.state.db_session_factory() as db:
                row = db.scalar(select(SessionRecord).where(SessionRecord.id == session_uuid))
                assert row is not None
                row.expires_at = utc_now() - timedelta(minutes=1)
                db.commit()
            return hits

        monkeypatch.setattr(app.state.vector_store, "search", _expire_session_mid_search)
        resp = client.post(
            "/api/v1/retrieval/search",
            json={"query": "expiration mid-retrieval", "retrieval_mode": "hybrid"},
            headers={"X-CSRF-Token": csrf},
        )
        assert resp.status_code == 401
