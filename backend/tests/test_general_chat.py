"""General chat regression coverage: privacy, independent quotas, fallback accounting."""

from pathlib import Path
from uuid import uuid4

from fastapi.testclient import TestClient
from sqlalchemy import select

from backend.app.rag import general_chat
from backend.app.storage.models import GlobalBudgetWindowRecord
from backend.tests.test_conversations_and_chat import _build_chat_app


def _chat(client, csrf, **payload):
    return client.post(
        "/api/v1/chat",
        json={"chat_mode": "general", "query": "Explain binary search", **payload},
        headers={"X-CSRF-Token": csrf},
    )


def test_general_chat_requires_own_consent_and_no_documents(tmp_path: Path) -> None:
    app = _build_chat_app(tmp_path, general_chat_turn_limit=1)
    with TestClient(app) as client:
        session = client.post("/api/v1/sessions").json()
        csrf = session["csrf_token"]
        assert _chat(client, csrf, external_processing_consented=True).status_code == 422
        assert _chat(client, csrf, document_ids=[str(uuid4())]).status_code == 422
        greeting = _chat(client, csrf, query="hello")
        assert greeting.status_code == 200, greeting.text
        assert greeting.json()["outbound_attempts"] == 0
        result = _chat(client, csrf, general_processing_consented=True)
        assert result.status_code == 200, result.text
        assert result.json()["retrieval_mode"] == "general"
        assert result.json()["citations"] == []
        assert result.json()["answer_status"] == "answered"
        current = client.get("/api/v1/sessions/current").json()
        assert current["general_ai_questions_used"] == 1
        assert current["ai_questions_used"] == 0
        assert _chat(client, csrf, general_processing_consented=True).status_code == 429
        assert _chat(client, csrf, query="he").status_code == 200


def test_cannot_mix_general_and_document_conversations(tmp_path: Path) -> None:
    app = _build_chat_app(tmp_path)
    with TestClient(app) as client:
        csrf = client.post("/api/v1/sessions").json()["csrf_token"]
        headers = {"X-CSRF-Token": csrf}
        doc = client.post("/api/v1/conversations", json={"title": "PDF"}, headers=headers).json()
        assert (
            _chat(
                client, csrf, conversation_id=doc["id"], general_processing_consented=True
            ).status_code
            == 409
        )
        general = client.post(
            "/api/v1/conversations",
            json={"title": "General", "chat_mode": "general"},
            headers=headers,
        ).json()
        grounded = client.post(
            "/api/v1/chat",
            json={"query": "Explain this topic", "conversation_id": general["id"]},
            headers=headers,
        )
        assert grounded.status_code == 409
        assert general["chat_mode"] == "general"
        with TestClient(app) as other:
            csrf2 = other.post("/api/v1/sessions").json()["csrf_token"]
            assert (
                _chat(
                    other, csrf2, conversation_id=general["id"], general_processing_consented=True
                ).status_code
                == 404
            )


def test_provider_fallback_is_bounded_and_consent_gated(tmp_path: Path, monkeypatch) -> None:
    app = _build_chat_app(
        tmp_path,
        llm_provider="groq",
        groq_api_key="test-groq-key",
        cloudflare_account_id="a" * 32,
        cloudflare_api_token="test-cloudflare-token",
        general_groq_daily_limit=1,
    )
    calls = []

    def fake_call(settings, provider, messages):
        calls.append((provider, messages))
        assert all("evidence" not in item["content"].lower() for item in messages)
        if provider == "cloudflare":
            raise general_chat.GeneralProviderFailure()
        return "Binary search splits a sorted search range in half.", "mock-model"

    monkeypatch.setattr(general_chat, "_provider_call", fake_call)
    with TestClient(app) as client:
        csrf = client.post("/api/v1/sessions").json()["csrf_token"]
        no_fallback = _chat(client, csrf, general_processing_consented=True)
        assert no_fallback.status_code == 200, no_fallback.text
        assert no_fallback.json()["answer_status"] == "provider_error"
        assert [c[0] for c in calls] == ["cloudflare"]
        yes = _chat(client, csrf, general_processing_consented=True, allow_general_fallback=True)
        assert yes.status_code == 200, yes.text
        assert yes.json()["provider"] == "groq"
        assert yes.json()["outbound_attempts"] == 2
        assert yes.json()["fallback_used"] is True
        assert yes.json()["citations"] == []
        exhausted = _chat(
            client, csrf, general_processing_consented=True, allow_general_fallback=True
        )
        assert exhausted.json()["answer_status"] == "provider_error"
        assert [c[0] for c in calls].count("groq") == 1
        current = client.get("/api/v1/sessions/current").json()
        assert current["general_ai_questions_used"] == 3
        assert current["ai_questions_used"] == 0
        with app.state.db_session_factory() as db:
            assert (
                db.scalar(
                    select(GlobalBudgetWindowRecord.used_count).where(
                        GlobalBudgetWindowRecord.budget_key == "global:outbound_llm"
                    )
                )
                == 1
            )


def test_local_greetings_match_language_without_ai(tmp_path: Path):
    app = _build_chat_app(tmp_path)
    with TestClient(app) as client:
        csrf = client.post("/api/v1/sessions").json()["csrf_token"]
        for query, reply in [("namaste", "नमस्ते"), ("Vanakkam!", "வணக்கம்")]:
            body = _chat(client, csrf, query=query).json()
            assert body["answer_text"].startswith(reply)
            assert body["outbound_attempts"] == 0
        assert client.get("/api/v1/sessions/current").json()["general_ai_questions_used"] == 0
