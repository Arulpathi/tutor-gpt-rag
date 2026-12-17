"""Streaming must preserve consent, request budgets and verification boundaries."""

import json
from pathlib import Path

from fastapi.testclient import TestClient

from backend.app.rag import general_chat
from backend.tests.test_conversations_and_chat import _build_chat_app, _setup_indexed_doc


def test_general_ndjson_stream_counts_and_consent(tmp_path: Path, monkeypatch) -> None:
    app = _build_chat_app(
        tmp_path,
        llm_provider="groq",
        groq_api_key="test-groq",
        cloudflare_account_id="a" * 32,
        cloudflare_api_token="test-cloudflare",
    )
    calls = []

    def provider(_settings, name, messages, emit):
        calls.append(name)
        assert "Respond in Tamil" in messages[0]["content"]
        emit("delta", "வணக்கம்")
        emit("delta", "!")
        return "வணக்கம்!", "mock"

    monkeypatch.setattr(general_chat, "_provider_call", provider)
    with TestClient(app) as client:
        csrf = client.post("/api/v1/sessions").json()["csrf_token"]
        headers = {"X-CSRF-Token": csrf, "Accept": "application/x-ndjson"}
        payload = {"query": "Explain searching", "chat_mode": "general", "answer_language": "ta"}
        response = client.post("/api/v1/chat", headers=headers, json=payload)
        events = [json.loads(line) for line in response.text.splitlines()]
        assert events[-1]["type"] == "error"
        assert events[-1]["error_code"] == "GENERAL_PROCESSING_CONSENT_REQUIRED"
        assert calls == []
        response = client.post(
            "/api/v1/chat", headers=headers, json=payload | {"general_processing_consented": True}
        )
        events = [json.loads(line) for line in response.text.splitlines()]
        assert response.headers["content-type"].startswith("application/x-ndjson")
        assert [e["text"] for e in events if e["type"] == "delta"] == ["வணக்கம்", "!"]
        assert events[-1]["data"]["answer_text"] == "வணக்கம்!"
        assert events[-1]["data"]["external_http_attempts"] == 1
        assert calls == ["cloudflare"]
        current = client.get("/api/v1/sessions/current").json()
        assert current["general_ai_questions_used"] == 1
        assert current["ai_questions_used"] == 0


def test_document_stream_never_emits_unverified_deltas(tmp_path: Path) -> None:
    app = _build_chat_app(tmp_path)
    with TestClient(app) as client:
        csrf = client.post("/api/v1/sessions").json()["csrf_token"]
        doc_id = _setup_indexed_doc(
            client, csrf, ["Reciprocal Rank Fusion uses smoothing constant k = 60."]
        )
        response = client.post(
            "/api/v1/chat",
            headers={"X-CSRF-Token": csrf, "Accept": "application/x-ndjson"},
            json={"query": "What smoothing constant k is used?", "document_ids": [doc_id]},
        )
        events = [json.loads(line) for line in response.text.splitlines()]
        assert all(event["type"] != "delta" for event in events)
        assert events[-1]["type"] == "result"
        assert events[-1]["data"]["answer_status"] == "answered"
        assert events[-1]["data"]["citations"]
