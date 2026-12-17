"""Integration tests for conversations, multi-turn grounded chat, budgets, and safety."""

import json
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from pathlib import Path
from uuid import UUID, uuid4

import httpx
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from backend.app.core.config import Settings
from backend.app.main import create_app
from backend.app.providers.llm import (
    FakeLLMProvider,
    GroqLLMProvider,
    LLMGenerationResponse,
    ProviderUnavailableError,
)
from backend.app.rag import chat_service as chat_service_mod
from backend.app.rag import citation_verifier as citation_verifier_mod
from backend.app.storage.database import Base
from backend.app.storage.models import (
    ConversationMessageRecord,
    ConversationRecord,
    SessionRecord,
    utc_now,
)
from backend.tests.pdf_fixtures import make_digital_pdf_bytes


def _build_chat_app(tmp_path: Path, **overrides: object):
    tmp_path.mkdir(parents=True, exist_ok=True)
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
        assert b1["outbound_attempts"] == 0
        assert b1["external_http_attempts"] == 0
        assert b1["fake_invocations"] == 1
        assert b1["provider_invocations"] == 1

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

        # Deleting source document redacts stored historical citation excerpts & assistant prose
        assert (
            client.delete(f"/api/v1/documents/{doc_id}", headers={"X-CSRF-Token": csrf}).status_code
            == 200
        )
        detail_after = client.get(f"/api/v1/conversations/{conv_id}").json()
        for msg in detail_after["messages"]:
            if msg["role"] == "assistant" and msg["citations"]:
                assert (
                    msg["content"]
                    == "[Response redacted because a cited source document was deleted.]"
                )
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

    # 2. External Groq HTTP repair retry + outbound budget exhaustion (no refunds!)
    groq_calls = 0

    def _malformed_then_valid_http(_request: httpx.Request) -> httpx.Response:
        nonlocal groq_calls
        groq_calls += 1
        if groq_calls == 1:
            content = "not json at all"
        else:
            content = json.dumps(
                {
                    "status": "answered",
                    "segments": [
                        {
                            "claim": "RRF uses k = 60.",
                            "citations": [
                                {"evidence_id": "E1", "quote": "Reciprocal Rank Fusion k = 60"}
                            ],
                        }
                    ],
                }
            )
        return httpx.Response(
            200,
            json={
                "model": "openai/gpt-oss-20b",
                "choices": [{"message": {"content": content}}],
                "usage": {"prompt_tokens": 20, "completion_tokens": 10, "total_tokens": 30},
            },
        )

    budget_app = _build_chat_app(
        tmp_path,
        llm_provider="groq",
        groq_max_retries=1,
        llm_server_outbound_limit=2,
        llm_session_chat_turn_limit=5,
    )
    mock_http = httpx.Client(
        transport=httpx.MockTransport(_malformed_then_valid_http),
        base_url="https://api.groq.com/openai/v1",
    )
    budget_app.state.llm_provider = GroqLLMProvider(
        api_key="test-key",
        model_name="openai/gpt-oss-20b",
        client=mock_http,
    )

    with TestClient(budget_app) as client:
        sess = client.post("/api/v1/sessions").json()
        csrf = sess["csrf_token"]
        _setup_indexed_doc(client, csrf, ["Reciprocal Rank Fusion k = 60."])

        # Consumes BOTH external outbound quota slots (1 malformed + 1 repair)
        ok_turn = client.post(
            "/api/v1/chat",
            json={
                "query": "Reciprocal Rank Fusion k = 60",
                "external_processing_consented": True,
                "allow_retrieval_fallback": False,
            },
            headers={"X-CSRF-Token": csrf},
        )
        assert ok_turn.status_code == 200
        ok_body = ok_turn.json()
        assert ok_body["answer_status"] == "answered"
        assert ok_body["outbound_attempts"] == 2
        assert ok_body["external_http_attempts"] == 2
        assert ok_body["fake_invocations"] == 0
        assert ok_body["provider_invocations"] == 2
        assert ok_body["repair_attempts"] == 1

        # Next turn finds server outbound budget exhausted -> 429 when fallback=False
        exhausted = client.post(
            "/api/v1/chat",
            json={
                "query": "Reciprocal Rank Fusion k = 60",
                "external_processing_consented": True,
                "allow_retrieval_fallback": False,
            },
            headers={"X-CSRF-Token": csrf},
        )
        assert exhausted.status_code == 429

    # 3. External 503 unavailability retries + triggers retrieval-only fallback
    fb_app = _build_chat_app(tmp_path, llm_provider="groq", groq_max_retries=1)
    fb_http = httpx.Client(
        transport=httpx.MockTransport(lambda _r: httpx.Response(503, json={})),
        base_url="https://api.groq.com/openai/v1",
    )
    fb_app.state.llm_provider = GroqLLMProvider(
        api_key="test-key",
        model_name="openai/gpt-oss-20b",
        client=fb_http,
    )
    with TestClient(fb_app) as client:
        sess = client.post("/api/v1/sessions").json()
        csrf = sess["csrf_token"]
        _setup_indexed_doc(client, csrf, ["Verified excerpt about CS204-FICT retrieval."])
        fb_resp = client.post(
            "/api/v1/chat",
            json={
                "query": "CS204-FICT retrieval",
                "external_processing_consented": True,
                "allow_retrieval_fallback": True,
            },
            headers={"X-CSRF-Token": csrf},
        )
        assert fb_resp.status_code == 200
        body = fb_resp.json()
        assert body["answer_status"] == "retrieval_only_fallback"
        assert body["fallback_used"] is True
        assert body["error_code"] == "LLM_PROVIDER_UNAVAILABLE"
        assert body["outbound_attempts"] == 2
        assert body["external_http_attempts"] == 2
        assert body["retry_attempts"] == 1
        assert len(body["citations"]) >= 1

        # With fallback=False and RateLimitError (429), records provider_error turn
        rl_http = httpx.Client(
            transport=httpx.MockTransport(lambda _r: httpx.Response(429, json={})),
            base_url="https://api.groq.com/openai/v1",
        )
        fb_app.state.llm_provider = GroqLLMProvider(
            api_key="test-key",
            model_name="openai/gpt-oss-20b",
            client=rl_http,
        )
        err_resp = client.post(
            "/api/v1/chat",
            json={
                "query": "CS204-FICT retrieval",
                "external_processing_consented": True,
                "allow_retrieval_fallback": False,
            },
            headers={"X-CSRF-Token": csrf},
        )
        assert err_resp.status_code == 429
        with fb_app.state.db_session_factory() as db:
            statuses = list(db.scalars(select(ConversationMessageRecord.answer_status)))
            assert "provider_error" in statuses


def test_format_followups_repair_quotes_without_bypassing_verification(tmp_path: Path) -> None:
    requests: list[dict] = []
    exact_quote = "CMM defines five maturity levels"
    fabricated_quote = "CMM defines seven maturity levels"

    def _respond(request: httpx.Request) -> httpx.Response:
        requests.append(json.loads(request.content))
        # Initial topic and first format follow-up succeed. The next follow-up's
        # first response contains a fabricated quote, then repairs it. A subsequent
        # follow-up fails both attempts and must never surface the fabricated claim.
        bad_quote = len(requests) in {3, 5, 6}
        content = json.dumps(
            {
                "status": "answered",
                "segments": [
                    {
                        "claim": fabricated_quote if bad_quote else exact_quote,
                        "citations": [
                            {
                                "evidence_id": "E1",
                                "quote": fabricated_quote if bad_quote else exact_quote,
                            }
                        ],
                    }
                ],
            }
        )
        return httpx.Response(
            200,
            json={
                "model": "openai/gpt-oss-20b",
                "choices": [{"message": {"content": content}}],
            },
        )

    app = _build_chat_app(tmp_path, llm_provider="groq", groq_max_retries=1)
    app.state.llm_provider = GroqLLMProvider(
        api_key="test-key",
        model_name="openai/gpt-oss-20b",
        client=httpx.Client(
            transport=httpx.MockTransport(_respond),
            base_url="https://api.groq.com/openai/v1",
        ),
    )
    with TestClient(app) as client:
        session = client.post("/api/v1/sessions").json()
        headers = {"X-CSRF-Token": session["csrf_token"]}
        _setup_indexed_doc(
            client,
            session["csrf_token"],
            [f"{exact_quote}: Initial, Repeatable, Defined, Managed, and Optimizing."],
        )

        def ask(query: str, conversation_id: str | None = None) -> dict:
            payload = {"query": query, "external_processing_consented": True}
            if conversation_id is not None:
                payload["conversation_id"] = conversation_id
            response = client.post("/api/v1/chat", json=payload, headers=headers)
            assert response.status_code == 200
            return response.json()

        first = ask("What is CMM?")
        conv_id = first["conversation_id"]
        assert first["answer_status"] == "answered"
        assert ask("in 5 lines", conv_id)["answer_status"] == "answered"
        repaired = ask("in 10 lines", conv_id)
        assert repaired["answer_status"] == "answered"
        assert exact_quote in repaired["answer_text"]
        assert fabricated_quote not in repaired["answer_text"]
        assert repaired["citations"][0]["excerpt"] == exact_quote
        assert repaired["external_http_attempts"] == 2
        assert repaired["repair_attempts"] == 1
        assert "Previous topic: What is CMM?" in requests[2]["messages"][1]["content"]
        assert "Current request: in 10 lines" in requests[2]["messages"][1]["content"]
        assert "QUOTE_MISMATCH" in requests[3]["messages"][-1]["content"]
        assert fabricated_quote not in json.dumps(requests[3]["messages"])

        refused = ask("in 12 lines", conv_id)
        assert refused["answer_status"] == "insufficient_evidence"
        assert refused["error_code"] == "QUOTE_MISMATCH"
        assert refused["citations"] == []
        assert fabricated_quote not in refused["answer_text"]
        assert refused["external_http_attempts"] == 2
        assert refused["repair_attempts"] == 1
        assert len(requests) == 6
        with app.state.db_session_factory() as db:
            session_row = db.get(SessionRecord, UUID(session["session_id"]))
            assert session_row is not None
            assert session_row.ai_questions_used == 4


def test_standalone_greetings_do_not_require_consent_or_consume_ai_quota(tmp_path: Path) -> None:
    app = _build_chat_app(tmp_path, llm_provider="groq", llm_session_chat_turn_limit=1)
    calls = 0

    def _respond(_request: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        content = json.dumps(
            {
                "status": "answered",
                "segments": [
                    {
                        "claim": "CMM defines five maturity levels.",
                        "citations": [
                            {"evidence_id": "E1", "quote": "CMM defines five maturity levels"}
                        ],
                    }
                ],
            }
        )
        return httpx.Response(200, json={"choices": [{"message": {"content": content}}]})

    app.state.llm_provider = GroqLLMProvider(
        api_key="test-key",
        model_name="openai/gpt-oss-20b",
        client=httpx.Client(
            transport=httpx.MockTransport(_respond),
            base_url="https://api.groq.com/openai/v1",
        ),
    )
    with TestClient(app) as client:
        session = client.post("/api/v1/sessions").json()
        headers = {"X-CSRF-Token": session["csrf_token"]}
        _setup_indexed_doc(client, session["csrf_token"], ["CMM defines five maturity levels."])
        for greeting in ("hi", "hey!", "hello", "thank you", "namaste", "vanakkam"):
            response = client.post("/api/v1/chat", json={"query": greeting}, headers=headers)
            assert response.status_code == 422
            assert response.json()["error_code"] == "NON_DOCUMENT_GREETING"
        assert calls == 0
        with app.state.db_session_factory() as db:
            row = db.get(SessionRecord, UUID(session["session_id"]))
            assert row is not None
            assert row.ai_questions_used == 0
        response = client.post(
            "/api/v1/chat",
            json={"query": "What are CMM maturity levels?", "external_processing_consented": True},
            headers=headers,
        )
        assert response.status_code == 200
        assert response.json()["answer_status"] == "answered"
        assert calls == 1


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


def test_multisource_redaction_excludes_redacted_history_from_future_prompts(
    tmp_path: Path,
) -> None:
    captured_prompts: list[str] = []

    def _responder(req):
        captured_prompts.append("\n".join(m.content for m in req.messages))
        user_msg = req.messages[-1].content
        if "Alpha corpus" in user_msg and "Beta corpus" in user_msg:
            import re

            alpha_id = "E1"
            beta_id = "E2"
            for ev_id, ev_body in re.findall(
                r'<evidence id="(E\d+)"[^>]*>(.*?)</evidence>', user_msg, re.DOTALL
            ):
                if "Alpha corpus" in ev_body:
                    alpha_id = ev_id
                if "Beta corpus" in ev_body:
                    beta_id = ev_id
            return LLMGenerationResponse(
                raw_text=json.dumps(
                    {
                        "status": "answered",
                        "segments": [
                            {
                                "claim": "Alpha and Beta define tokens one and two.",
                                "citations": [
                                    {
                                        "evidence_id": alpha_id,
                                        "quote": "Alpha corpus defines UNIQUE_ALPHA_TOKEN",
                                    },
                                    {
                                        "evidence_id": beta_id,
                                        "quote": "Beta corpus defines UNIQUE_BETA_TOKEN",
                                    },
                                ],
                            }
                        ],
                    }
                ),
                provider="fake",
                model="fake-grounded-v1",
                prompt_tokens=25,
                completion_tokens=15,
                total_tokens=40,
                latency_ms=1.0,
                used_structured_output=True,
            )
        return FakeLLMProvider().generate(req)

    app = _build_chat_app(tmp_path)
    app.state.llm_provider = FakeLLMProvider(responder=_responder)

    with TestClient(app) as client:
        sess = client.post("/api/v1/sessions").json()
        csrf = sess["csrf_token"]
        doc_a = _setup_indexed_doc(
            client,
            csrf,
            ["Alpha corpus defines UNIQUE_ALPHA_TOKEN as part one."],
            name="alpha.pdf",
        )
        doc_b = _setup_indexed_doc(
            client,
            csrf,
            ["Beta corpus defines UNIQUE_BETA_TOKEN as part two."],
            name="beta.pdf",
        )

        first = client.post(
            "/api/v1/chat",
            json={"query": "Explain UNIQUE_ALPHA_TOKEN and UNIQUE_BETA_TOKEN"},
            headers={"X-CSRF-Token": csrf},
        )
        assert first.status_code == 200
        body = first.json()
        conv_id = body["conversation_id"]
        assert body["answer_status"] == "answered"
        assert {c["document_id"] for c in body["citations"]} == {doc_a, doc_b}

        # Delete ONLY doc_a: entire multi-source assistant response must be redacted
        assert (
            client.delete(f"/api/v1/documents/{doc_a}", headers={"X-CSRF-Token": csrf}).status_code
            == 200
        )
        detail = client.get(f"/api/v1/conversations/{conv_id}").json()
        assistant_msg = detail["messages"][1]
        assert (
            assistant_msg["content"]
            == "[Response redacted because a cited source document was deleted.]"
        )
        assert assistant_msg["error_code"] == "SOURCE_DELETED_REDACTED"
        for cit in assistant_msg["citations"]:
            if cit["document_id"] == doc_a:
                assert cit["source_deleted"] is True
                assert cit["excerpt"] == "[Source document deleted]"
            else:
                assert cit["excerpt"] == "[Excerpt removed with redacted response]"

        # Next turn scoped to doc_b MUST NOT pass redacted assistant message in prompt history
        second = client.post(
            "/api/v1/chat",
            json={
                "conversation_id": conv_id,
                "document_ids": [doc_b],
                "query": "What does UNIQUE_BETA_TOKEN define?",
            },
            headers={"X-CSRF-Token": csrf},
        )
        assert second.status_code == 200
        assert "[Response redacted" not in captured_prompts[-1]
        assert '<turn role="assistant">' not in captured_prompts[-1]
        assert "define tokens one and two" not in captured_prompts[-1]


def test_deletion_races_before_between_during_fallback_and_persistence(
    tmp_path: Path, monkeypatch
) -> None:
    # 1. Deletion before first provider transmission (right after prompt assembly, before LLM)
    app1 = _build_chat_app(tmp_path / "r1")
    with TestClient(app1) as client:
        sess = client.post("/api/v1/sessions").json()
        csrf = sess["csrf_token"]
        doc_id = _setup_indexed_doc(client, csrf, ["RACE_DOC_ONE smoothing constant k = 60."])
        llm_calls = 0

        def _count_llm(_req):
            nonlocal llm_calls
            llm_calls += 1
            return FakeLLMProvider().generate(_req)

        app1.state.llm_provider = FakeLLMProvider(responder=_count_llm)
        orig_build_msgs = chat_service_mod.build_grounded_messages

        def _delete_before_first_attempt(**kwargs):
            msgs = orig_build_msgs(**kwargs)
            client.delete(f"/api/v1/documents/{doc_id}", headers={"X-CSRF-Token": csrf})
            return msgs

        monkeypatch.setattr(
            chat_service_mod, "build_grounded_messages", _delete_before_first_attempt
        )
        r = client.post(
            "/api/v1/chat",
            json={"query": "RACE_DOC_ONE smoothing constant"},
            headers={"X-CSRF-Token": csrf},
        )
        assert r.status_code == 409
        assert r.json()["error_code"] == "SOURCE_DELETED_DURING_GENERATION"
        assert llm_calls == 0
        monkeypatch.undo()

    # 2. Deletion BETWEEN provider attempts (attempt 1 fails, doc deleted -> attempt 2 aborted)
    app2 = _build_chat_app(tmp_path / "r2", groq_max_retries=1)
    with TestClient(app2) as client:
        sess = client.post("/api/v1/sessions").json()
        csrf = sess["csrf_token"]
        doc_id = _setup_indexed_doc(client, csrf, ["RACE_DOC_TWO smoothing constant k = 60."])
        calls2 = 0

        def _fail_and_delete(_req):
            nonlocal calls2
            calls2 += 1
            client.delete(f"/api/v1/documents/{doc_id}", headers={"X-CSRF-Token": csrf})
            raise ProviderUnavailableError("transient 503")

        app2.state.llm_provider = FakeLLMProvider(responder=_fail_and_delete)
        r2 = client.post(
            "/api/v1/chat",
            json={"query": "RACE_DOC_TWO smoothing constant"},
            headers={"X-CSRF-Token": csrf},
        )
        assert r2.status_code == 409
        assert r2.json()["error_code"] == "SOURCE_DELETED_DURING_GENERATION"
        assert calls2 == 1

    # 3. Deletion DURING retrieval-only fallback (error after retry, doc deleted before fallback)
    app3 = _build_chat_app(tmp_path / "r3", groq_max_retries=0)
    with TestClient(app3) as client:
        sess = client.post("/api/v1/sessions").json()
        csrf = sess["csrf_token"]
        doc_id = _setup_indexed_doc(client, csrf, ["RACE_DOC_THREE smoothing constant k = 60."])

        def _error_no_retry(_req):
            raise ProviderUnavailableError("503 down")

        orig_fb_helper = chat_service_mod._fallback_citations_from_evidence

        def _delete_during_fallback(ev):
            client.delete(f"/api/v1/documents/{doc_id}", headers={"X-CSRF-Token": csrf})
            return orig_fb_helper(ev)

        app3.state.llm_provider = FakeLLMProvider(responder=_error_no_retry)
        monkeypatch.setattr(
            chat_service_mod, "_fallback_citations_from_evidence", _delete_during_fallback
        )
        r3 = client.post(
            "/api/v1/chat",
            json={"query": "RACE_DOC_THREE smoothing constant", "allow_retrieval_fallback": True},
            headers={"X-CSRF-Token": csrf},
        )
        assert r3.status_code == 409
        assert r3.json()["error_code"] == "SOURCE_DELETED_DURING_GENERATION"
        monkeypatch.undo()

    # 4. Deletion BETWEEN citation verification and final transactional persistence
    app4 = _build_chat_app(tmp_path / "r4")
    with TestClient(app4) as client:
        sess = client.post("/api/v1/sessions").json()
        csrf = sess["csrf_token"]
        doc_id = _setup_indexed_doc(client, csrf, ["RACE_DOC_FOUR smoothing constant k = 60."])
        orig_verify = citation_verifier_mod.verify_citations_and_evidence

        def _delete_after_verify(db, **kwargs):
            verified = orig_verify(db, **kwargs)
            assert verified.answer_status == "answered"
            client.delete(f"/api/v1/documents/{doc_id}", headers={"X-CSRF-Token": csrf})
            return verified

        monkeypatch.setattr(chat_service_mod, "verify_citations_and_evidence", _delete_after_verify)
        r4 = client.post(
            "/api/v1/chat",
            json={"query": "RACE_DOC_FOUR smoothing constant"},
            headers={"X-CSRF-Token": csrf},
        )
        assert r4.status_code == 409
        assert r4.json()["error_code"] == "SOURCE_DELETED_DURING_GENERATION"


def test_concurrent_same_conversation_turns_rejected_cleanly(tmp_path: Path) -> None:
    app = _build_chat_app(tmp_path)
    with TestClient(app) as client:
        sess = client.post("/api/v1/sessions").json()
        csrf = sess["csrf_token"]
        cookies = dict(client.cookies)
        _setup_indexed_doc(client, csrf, ["Concurrency test smoothing constant k = 60."])
        conv = client.post(
            "/api/v1/conversations",
            json={"title": "Concurrent Conv"},
            headers={"X-CSRF-Token": csrf},
        ).json()
        conv_id = conv["id"]

        import threading

        entered = threading.Event()
        release = threading.Event()
        orig_gen = app.state.llm_provider.generate

        def _slow_gen(req):
            entered.set()
            release.wait(timeout=3.0)
            return orig_gen(req)

        app.state.llm_provider.generate = _slow_gen  # type: ignore[method-assign]

        def _send_turn(query: str) -> int:
            with TestClient(app) as wc:
                for k, v in cookies.items():
                    wc.cookies.set(k, v)
                resp = wc.post(
                    "/api/v1/chat",
                    json={"conversation_id": conv_id, "query": query},
                    headers={"X-CSRF-Token": csrf},
                )
                return resp.status_code

        with ThreadPoolExecutor(max_workers=2) as pool:
            f1 = pool.submit(_send_turn, "Turn 1 smoothing constant k = 60")
            assert entered.wait(timeout=2.0)
            f2 = pool.submit(_send_turn, "Turn 2 smoothing constant k = 60")
            s2 = f2.result(timeout=2.0)
            release.set()
            s1 = f1.result(timeout=2.0)

        assert sorted([s1, s2]) == [200, 409]


def test_strict_groq_rejection_recovers_with_budgeted_json_mode(tmp_path: Path) -> None:
    formats: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        data = json.loads(request.content)
        formats.append(data["response_format"]["type"])
        if len(formats) == 1:
            return httpx.Response(400, json={"error": {"code": "json_validate_failed"}})
        content = json.dumps(
            {
                "status": "answered",
                "segments": [
                    {
                        "claim": "RRF uses k = 60.",
                        "citations": [
                            {"evidence_id": "E1", "quote": "Reciprocal Rank Fusion k = 60"}
                        ],
                    }
                ],
            }
        )
        return httpx.Response(200, json={"choices": [{"message": {"content": content}}]})

    app = _build_chat_app(
        tmp_path,
        llm_provider="groq",
        groq_max_retries=1,
        llm_server_outbound_limit=10,
        llm_daily_outbound_limit=2,
        llm_minute_outbound_limit=6,
    )
    app.state.llm_provider = GroqLLMProvider(
        api_key="test-key",
        client=httpx.Client(
            transport=httpx.MockTransport(handler), base_url="https://api.groq.com/openai/v1"
        ),
    )
    with TestClient(app) as client:
        csrf = client.post("/api/v1/sessions").json()["csrf_token"]
        _setup_indexed_doc(client, csrf, ["Reciprocal Rank Fusion k = 60."])
        payload = {
            "query": "Reciprocal Rank Fusion k = 60",
            "external_processing_consented": True,
            "allow_retrieval_fallback": False,
        }
        response = client.post("/api/v1/chat", json=payload, headers={"X-CSRF-Token": csrf})
        assert response.status_code == 200
        assert response.json()["answer_status"] == "answered"
        assert response.json()["external_http_attempts"] == 2
        assert response.json()["retry_attempts"] == 1
        assert formats == ["json_schema", "json_object"]
        assert client.get("/api/v1/sessions/current").json()["ai_questions_used"] == 1

        # Both attempts counted toward daily budget, no question lost when denied.
        denied = client.post("/api/v1/chat", json=payload, headers={"X-CSRF-Token": csrf})
        assert denied.status_code == 429
        assert client.get("/api/v1/sessions/current").json()["ai_questions_used"] == 1
        assert len(formats) == 2


def test_bad_json_shows_only_real_source_passages(tmp_path: Path) -> None:
    app = _build_chat_app(tmp_path, llm_provider="groq", groq_max_retries=0)
    app.state.llm_provider = GroqLLMProvider(
        api_key="test-key",
        model_name="openai/gpt-oss-20b",
        client=httpx.Client(
            transport=httpx.MockTransport(
                lambda _: httpx.Response(
                    200, json={"choices": [{"message": {"content": "bad model output"}}]}
                )
            ),
            base_url="https://api.groq.com/openai/v1",
        ),
    )
    with TestClient(app) as client:
        csrf = client.post("/api/v1/sessions").json()["csrf_token"]
        _setup_indexed_doc(client, csrf, ["Project planning covers scope and effort."])
        body = client.post(
            "/api/v1/chat",
            headers={"X-CSRF-Token": csrf},
            json={
                "query": "Explain the project planning PDF",
                "external_processing_consented": True,
            },
        ).json()
        assert body["answer_status"] == "retrieval_only_fallback"
        assert "Project planning" in body["citations"][0]["excerpt"]
        assert "bad model output" not in str(body)


@pytest.mark.parametrize("bad_quote", [False, True])
def test_tamil_repair_keeps_original_source_quote(tmp_path: Path, bad_quote: bool) -> None:
    attempts = []
    quote = "Project planning defines scope."

    def respond(request):
        attempts.append(json.loads(request.content))
        claim = quote if len(attempts) == 1 else "திட்டமிடல் பணியின் எல்லையை வரையறுக்கிறது."
        cited = "Invented phrase" if bad_quote else quote
        obj = {
            "status": "answered",
            "segments": [{"claim": claim, "citations": [{"evidence_id": "E1", "quote": cited}]}],
        }
        return httpx.Response(200, json={"choices": [{"message": {"content": json.dumps(obj)}}]})

    app = _build_chat_app(tmp_path, llm_provider="groq", groq_max_retries=1)
    app.state.llm_provider = GroqLLMProvider(
        api_key="test-key",
        model_name="openai/gpt-oss-20b",
        client=httpx.Client(
            transport=httpx.MockTransport(respond), base_url="https://api.groq.com/openai/v1"
        ),
    )
    with TestClient(app) as client:
        csrf = client.post("/api/v1/sessions").json()["csrf_token"]
        _setup_indexed_doc(client, csrf, [quote])
        body = client.post(
            "/api/v1/chat",
            headers={"X-CSRF-Token": csrf},
            json={
                "query": "Explain project planning",
                "external_processing_consented": True,
                "answer_language": "ta",
            },
        ).json()
        if bad_quote:
            assert body["answer_status"] == "retrieval_only_fallback"
            assert body["error_code"] == "QUOTE_MISMATCH"
            assert "தமிழில்" in body["answer_text"]
            assert "Invented phrase" not in json.dumps(body)
            assert "திட்டமிடல்" not in body["answer_text"]
        else:
            assert body["answer_status"] == "answered"
            assert "திட்டமிடல்" in body["answer_text"]
        assert body["citations"][0]["excerpt"] == quote
        assert body["external_http_attempts"] == 2
        assert client.get("/api/v1/sessions/current").json()["ai_questions_used"] == 1
