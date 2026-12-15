"""Integration tests for conversations, multi-turn grounded chat, budgets, and safety."""

from datetime import timedelta
from pathlib import Path
from uuid import UUID, uuid4

from fastapi.testclient import TestClient
from sqlalchemy import select

from backend.app.core.config import Settings
from backend.app.main import create_app
from backend.app.providers.llm import (
    FakeLLMProvider,
    LLMGenerationResponse,
    ProviderRateLimitError,
    ProviderUnavailableError,
)
from backend.app.storage.database import Base
from backend.app.storage.models import (
    ConversationMessageRecord,
    ConversationRecord,
    SessionRecord,
    utc_now,
)
from backend.tests.pdf_fixtures import make_digital_pdf_bytes


def _build_chat_app(tmp_path: Path, **overrides: object):
    db_path = tmp_path / f"chat_{uuid4().hex[:8]}.db"
    params: dict[str, object] = {
        "app_env": "test",
        "database_url": f"sqlite:///{db_path}",
        "embedding_provider": "fake",
        "llm_provider": "fake",
        "qdrant_mode": "memory",
        "qdrant_collection": f"test_chat_{uuid4().hex[:8]}",
        "temp_upload_dir": str(tmp_path / "uploads"),
    }
    params.update(overrides)
    settings = Settings(**params)  # type: ignore[arg-type]
    app = create_app(settings)
    Base.metadata.create_all(bind=app.state.db_engine)
    return app


def _setup_indexed_doc(
    client: TestClient, csrf: str, pages: list[str], name: str = "notes.pdf"
) -> str:
    pdf = make_digital_pdf_bytes(pages)
    up = client.post(
        "/api/v1/documents",
        files={"file": (name, pdf, "application/pdf")},
        headers={"X-CSRF-Token": csrf},
    )
    assert up.status_code == 201
    doc_id = up.json()["id"]
    idx = client.post(f"/api/v1/documents/{doc_id}/index", headers={"X-CSRF-Token": csrf})
    assert idx.status_code == 200
    return doc_id


def test_conversation_crud_isolation_pagination_and_session_cascade(tmp_path: Path) -> None:
    app = _build_chat_app(tmp_path, max_conversations_per_session=2)
    with TestClient(app) as client_a, TestClient(app) as client_b:
        sa = client_a.post("/api/v1/sessions").json()
        sb = client_b.post("/api/v1/sessions").json()
        csrf_a, csrf_b = sa["csrf_token"], sb["csrf_token"]

        doc_a = _setup_indexed_doc(
            client_a,
            csrf_a,
            ["Reciprocal Rank Fusion uses smoothing constant k = 60."],
        )

        # Cross-session document scope rejected on conversation creation
        cross_create = client_b.post(
            "/api/v1/conversations",
            json={"title": "Cross", "document_ids": [doc_a]},
            headers={"X-CSRF-Token": csrf_b},
        )
        assert cross_create.status_code == 404

        c1 = client_a.post(
            "/api/v1/conversations",
            json={"title": "Conv One", "document_ids": [doc_a]},
            headers={"X-CSRF-Token": csrf_a},
        )
        assert c1.status_code == 201
        c1_id = c1.json()["id"]

        c2 = client_a.post(
            "/api/v1/conversations",
            json={"title": "Conv Two"},
            headers={"X-CSRF-Token": csrf_a},
        )
        assert c2.status_code == 201

        # Enforces max_conversations_per_session=2
        c3 = client_a.post(
            "/api/v1/conversations",
            json={"title": "Conv Three"},
            headers={"X-CSRF-Token": csrf_a},
        )
        assert c3.status_code == 422
        assert c3.json()["error_code"] == "CONVERSATION_QUOTA_EXCEEDED"

        # List pagination works & isolates sessions
        listed = client_a.get("/api/v1/conversations?limit=1&offset=0").json()
        assert listed["total"] == 2
        assert len(listed["items"]) == 1
        assert client_b.get("/api/v1/conversations").json()["total"] == 0

        # Cross-session get / delete / chat denied with 404
        assert client_b.get(f"/api/v1/conversations/{c1_id}").status_code == 404
        assert (
            client_b.delete(
                f"/api/v1/conversations/{c1_id}", headers={"X-CSRF-Token": csrf_b}
            ).status_code
            == 404
        )
        assert (
            client_b.post(
                "/api/v1/chat",
                json={"conversation_id": c1_id, "query": "What is k?"},
                headers={"X-CSRF-Token": csrf_b},
            ).status_code
            == 404
        )

        # Deleting conversation succeeds cleanly
        assert (
            client_a.delete(
                f"/api/v1/conversations/{c1_id}", headers={"X-CSRF-Token": csrf_a}
            ).status_code
            == 200
        )
        assert client_a.get(f"/api/v1/conversations/{c1_id}").status_code == 404

        # Deleting session cascade-deletes remaining conversation
        assert (
            client_a.delete(
                "/api/v1/sessions/current", headers={"X-CSRF-Token": csrf_a}
            ).status_code
            == 200
        )
        with app.state.db_session_factory() as db:
            assert (
                db.scalar(
                    select(ConversationRecord).where(
                        ConversationRecord.session_id == UUID(sa["session_id"])
                    )
                )
                is None
            )


def test_multiturn_chat_followup_unanswerable_and_doc_delete_redaction(tmp_path: Path) -> None:
    app = _build_chat_app(tmp_path)
    with TestClient(app) as client:
        sess = client.post("/api/v1/sessions").json()
        csrf = sess["csrf_token"]
        doc_id = _setup_indexed_doc(
            client,
            csrf,
            [
                "Reciprocal Rank Fusion combines dense and BM25 candidates with constant k = 60.",
                "Table 2.1 notes BM25 excels on CS204-FICT and ERR_TOKEN_BUDGET exact matches.",
            ],
            name="cs204_notes.pdf",
        )

        # Turn 1 creates conversation automatically and answers with canonical citation
        t1 = client.post(
            "/api/v1/chat",
            json={"query": "What is Reciprocal Rank Fusion?", "document_ids": [doc_id]},
            headers={"X-CSRF-Token": csrf},
        )
        assert t1.status_code == 200
        b1 = t1.json()
        conv_id = b1["conversation_id"]
        assert b1["answer_status"] == "answered"
        assert len(b1["citations"]) >= 1
        assert b1["citations"][0]["filename"] == "cs204_notes.pdf"
        assert b1["citations"][0]["page_number"] == 1
        assert b1["outbound_attempts"] == 1

        # Turn 2 follow-up resolves prior question context cleanly
        t2 = client.post(
            "/api/v1/chat",
            json={"conversation_id": conv_id, "query": "What smoothing constant k does it use?"},
            headers={"X-CSRF-Token": csrf},
        )
        assert t2.status_code == 200
        assert t2.json()["answer_status"] == "answered"
        assert "60" in t2.json()["answer_text"]

        # Turn 3 unanswerable refuses cleanly
        t3 = client.post(
            "/api/v1/chat",
            json={"conversation_id": conv_id, "query": "Who won the 2024 Nobel Prize in Physics?"},
            headers={"X-CSRF-Token": csrf},
        )
        assert t3.status_code == 200
        assert t3.json()["answer_status"] == "insufficient_evidence"
        assert t3.json()["citations"] == []

        detail = client.get(f"/api/v1/conversations/{conv_id}?limit=10").json()
        assert detail["total_messages"] == 6
        assert [m["sequence_number"] for m in detail["messages"]] == [1, 2, 3, 4, 5, 6]

        # Deleting source document redacts stored historical citation excerpts
        assert (
            client.delete(f"/api/v1/documents/{doc_id}", headers={"X-CSRF-Token": csrf}).status_code
            == 200
        )
        detail_after = client.get(f"/api/v1/conversations/{conv_id}").json()
        for msg in detail_after["messages"]:
            for cit in msg["citations"]:
                assert cit["source_deleted"] is True
                assert cit["excerpt"] == "[Source document deleted]"


def test_consent_gate_retry_accounting_fallback_and_quota_no_refund(tmp_path: Path) -> None:
    # 1. External consent gate blocks Groq mode when consent is False
    groq_app = _build_chat_app(tmp_path, llm_provider="groq")
    with TestClient(groq_app) as client:
        sess = client.post("/api/v1/sessions").json()
        csrf = sess["csrf_token"]
        _setup_indexed_doc(
            client,
            csrf,
            ["CONSENT_DOC covers smoothing constant k = 60 in Reciprocal Rank Fusion."],
        )
        blocked = client.post(
            "/api/v1/chat",
            json={"query": "CONSENT_DOC", "external_processing_consented": False},
            headers={"X-CSRF-Token": csrf},
        )
        assert blocked.status_code == 422
        assert blocked.json()["error_code"] == "EXTERNAL_PROCESSING_CONSENT_REQUIRED"

    # 2. Repair retry + server outbound budget exhaustion (no refunds!)
    calls = 0

    def _malformed_then_valid(req):
        nonlocal calls
        calls += 1
        if calls == 1:
            return LLMGenerationResponse(
                raw_text="not json at all",
                provider="fake",
                model="fake-v1",
                prompt_tokens=10,
                completion_tokens=4,
                total_tokens=14,
                latency_ms=1.0,
                used_structured_output=False,
            )
        return FakeLLMProvider().generate(req)

    budget_app = _build_chat_app(
        tmp_path,
        groq_max_retries=1,
        llm_server_outbound_limit=2,
        llm_session_chat_turn_limit=5,
    )
    budget_app.state.llm_provider = FakeLLMProvider(responder=_malformed_then_valid)

    with TestClient(budget_app) as client:
        sess = client.post("/api/v1/sessions").json()
        csrf = sess["csrf_token"]
        _setup_indexed_doc(client, csrf, ["Reciprocal Rank Fusion k = 60."])

        # Consumes BOTH outbound quota slots (1 malformed + 1 repair) -> succeeds with 2 attempts
        ok_turn = client.post(
            "/api/v1/chat",
            json={"query": "Reciprocal Rank Fusion k = 60", "allow_retrieval_fallback": False},
            headers={"X-CSRF-Token": csrf},
        )
        assert ok_turn.status_code == 200
        assert ok_turn.json()["answer_status"] == "answered"
        assert ok_turn.json()["outbound_attempts"] == 2

        # Next turn finds server outbound budget exhausted -> 429 when fallback=False
        exhausted = client.post(
            "/api/v1/chat",
            json={"query": "Reciprocal Rank Fusion k = 60", "allow_retrieval_fallback": False},
            headers={"X-CSRF-Token": csrf},
        )
        assert exhausted.status_code == 429

    # 3. Provider unavailability triggers retrieval-only fallback cleanly without hallucinating
    fb_app = _build_chat_app(tmp_path, groq_max_retries=1)
    fb_app.state.llm_provider = FakeLLMProvider(
        responder=lambda _r: (_ for _ in ()).throw(ProviderUnavailableError("Groq 503"))
    )
    with TestClient(fb_app) as client:
        sess = client.post("/api/v1/sessions").json()
        csrf = sess["csrf_token"]
        _setup_indexed_doc(client, csrf, ["Verified excerpt about CS204-FICT retrieval."])
        fb_resp = client.post(
            "/api/v1/chat",
            json={"query": "CS204-FICT retrieval", "allow_retrieval_fallback": True},
            headers={"X-CSRF-Token": csrf},
        )
        assert fb_resp.status_code == 200
        body = fb_resp.json()
        assert body["answer_status"] == "retrieval_only_fallback"
        assert body["fallback_used"] is True
        assert body["error_code"] == "LLM_PROVIDER_UNAVAILABLE"
        assert body["outbound_attempts"] == 2  # initial + 1 retry
        assert len(body["citations"]) >= 1

        # With fallback=False and RateLimitError, returns 429 and records provider_error turn
        fb_app.state.llm_provider = FakeLLMProvider(
            responder=lambda _r: (_ for _ in ()).throw(ProviderRateLimitError())
        )
        err_resp = client.post(
            "/api/v1/chat",
            json={"query": "CS204-FICT retrieval", "allow_retrieval_fallback": False},
            headers={"X-CSRF-Token": csrf},
        )
        assert err_resp.status_code == 429
        with fb_app.state.db_session_factory() as db:
            statuses = list(db.scalars(select(ConversationMessageRecord.answer_status)))
            assert "provider_error" in statuses


def test_session_expiration_mid_chat_rejected_cleanly(tmp_path: Path) -> None:
    app = _build_chat_app(tmp_path)
    with TestClient(app) as client:
        sess = client.post("/api/v1/sessions").json()
        csrf = sess["csrf_token"]
        session_uuid = UUID(sess["session_id"])
        _setup_indexed_doc(client, csrf, ["Mid-generation expiration check text."])

        orig_gen = app.state.llm_provider.generate

        def _expire_during_llm(req):
            with app.state.db_session_factory() as db:
                row = db.scalar(select(SessionRecord).where(SessionRecord.id == session_uuid))
                assert row is not None
                row.expires_at = utc_now() - timedelta(minutes=1)
                db.commit()
            return orig_gen(req)

        app.state.llm_provider.generate = _expire_during_llm  # type: ignore[method-assign]
        resp = client.post(
            "/api/v1/chat",
            json={"query": "Mid-generation expiration check"},
            headers={"X-CSRF-Token": csrf},
        )
        assert resp.status_code == 401
