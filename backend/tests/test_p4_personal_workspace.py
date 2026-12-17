"""Regression tests for P4 dual workspace modes, strict limits, and persistent budgets."""

from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta
from pathlib import Path

from fastapi.testclient import TestClient

from backend.app.core.config import Settings
from backend.app.core.security import ensure_utc
from backend.app.main import create_app
from backend.app.providers.llm import LLMGenerationRequest, LLMGenerationResponse, LLMProvider
from backend.app.storage.database import Base
from backend.tests.pdf_fixtures import (
    make_digital_pdf_bytes,
    make_encrypted_pdf_bytes,
    make_image_only_pdf_bytes,
)


def _build_p4_app(tmp_path: Path, **overrides: object):
    tmp_path.mkdir(parents=True, exist_ok=True)
    db_path = tmp_path / "p4_test.db"
    defaults: dict[str, object] = {
        "app_env": "test",
        "database_url": f"sqlite:///{db_path.as_posix()}",
        "embedding_provider": "fake",
        "llm_provider": "fake",
        "qdrant_mode": "memory",
        "temp_upload_dir": str(tmp_path / "uploads"),
        "upload_rate_limit": 50,
        "session_create_rate_limit": 50,
    }
    defaults.update(overrides)
    settings = Settings(**defaults)  # type: ignore[arg-type]
    app = create_app(settings)
    Base.metadata.create_all(bind=app.state.db_engine)
    return app, settings


class _MockExternalGroqProvider(LLMProvider):
    provider_name = "groq"
    model_name = "openai/gpt-oss-20b"
    is_external = True

    def generate(self, request: LLMGenerationRequest) -> LLMGenerationResponse:
        del request
        return LLMGenerationResponse(
            raw_text=(
                '{"answer_status":"insufficient_evidence","segments":[],'
                '"unanswered_reason":"Mock refusal"}'
            ),
            model=self.model_name,
            provider=self.provider_name,
            latency_ms=10.0,
            prompt_tokens=20,
            completion_tokens=10,
            total_tokens=30,
            used_structured_output=True,
        )


def test_feature_flag_gating_and_capabilities_endpoint(tmp_path: Path) -> None:
    # 1. Demo-only flag active (production safe default): personal creation rejected with 403
    app_locked, _ = _build_p4_app(
        tmp_path / "locked",
        public_demo_only_mode=True,
        personal_workspace_enabled=False,
    )
    with TestClient(app_locked) as client:  # type: ignore[arg-type]
        caps = client.get("/api/v1/sessions/capabilities")
        assert caps.status_code == 200
        assert caps.json()["personal_workspace_enabled"] is False
        assert caps.json()["public_demo_only"] is True
        assert caps.json()["personal_limits"]["max_documents"] == 2
        assert caps.json()["personal_limits"]["max_upload_bytes"] == 2 * 1024 * 1024
        assert caps.json()["personal_limits"]["max_pdf_pages"] == 20
        assert caps.json()["personal_limits"]["max_chunks_per_doc"] == 40
        assert caps.json()["personal_limits"]["max_ai_questions"] == 5
        assert caps.json()["personal_limits"]["ttl_seconds"] == 7200

        denied = client.post("/api/v1/sessions", json={"mode": "personal"})
        assert denied.status_code == 403
        assert denied.json()["error_code"] == "PERSONAL_WORKSPACE_DISABLED"

        default_sess = client.post("/api/v1/sessions")
        assert default_sess.status_code == 201
        assert default_sess.json()["mode"] == "demo"

    # 2. Explicitly enabled personal workspaces
    app_open, _ = _build_p4_app(
        tmp_path / "open",
        public_demo_only_mode=False,
        personal_workspace_enabled=True,
    )
    with TestClient(app_open) as client:  # type: ignore[arg-type]
        caps = client.get("/api/v1/sessions/capabilities").json()
        assert caps["personal_workspace_enabled"] is True

        personal = client.post("/api/v1/sessions", json={"mode": "personal"})
        assert personal.status_code == 201
        pdata = personal.json()
        assert pdata["mode"] == "personal"
        assert pdata["public_demo_only"] is False
        assert pdata["max_documents"] == 2
        assert pdata["max_upload_bytes"] == 2 * 1024 * 1024
        assert pdata["max_pdf_pages"] == 20
        assert pdata["max_chunks_per_doc"] == 40
        assert pdata["max_ai_questions"] == 5
        assert pdata["ai_questions_used"] == 0


def test_demo_vs_personal_isolation_and_mode_enforcement(tmp_path: Path) -> None:
    app, _ = _build_p4_app(tmp_path, personal_workspace_enabled=True, public_demo_only_mode=False)

    demo_client = TestClient(app)  # type: ignore[arg-type]
    personal_client = TestClient(app)  # type: ignore[arg-type]

    # Invalid mode payload rejected cleanly
    assert demo_client.post("/api/v1/sessions", json={"mode": "admin"}).status_code == 422

    # Demo session rejects arbitrary non-allowlisted PDF upload even when personal mode is enabled!
    demo_sess = demo_client.post("/api/v1/sessions", json={"mode": "demo"})
    assert demo_sess.status_code == 201
    assert demo_sess.json()["mode"] == "demo"
    demo_csrf = demo_sess.json()["csrf_token"]

    custom_pdf = make_digital_pdf_bytes(["Personal confidential study note alpha=1."])
    blocked_demo_up = demo_client.post(
        "/api/v1/documents",
        files={"file": ("custom.pdf", custom_pdf, "application/pdf")},
        headers={"X-CSRF-Token": demo_csrf},
    )
    assert blocked_demo_up.status_code == 403
    assert blocked_demo_up.json()["error_code"] == "PUBLIC_SYNTHETIC_DEMO_ONLY"

    # Personal session uploads custom PDF cleanly; Demo session cannot read or delete it
    p_sess = personal_client.post("/api/v1/sessions", json={"mode": "personal"})
    assert p_sess.status_code == 201
    p_csrf = p_sess.json()["csrf_token"]

    # Missing/wrong CSRF rejected
    assert (
        personal_client.post(
            "/api/v1/documents",
            files={"file": ("note.pdf", custom_pdf, "application/pdf")},
        ).status_code
        == 403
    )

    up = personal_client.post(
        "/api/v1/documents",
        files={"file": ("note.pdf", custom_pdf, "application/pdf")},
        headers={"X-CSRF-Token": p_csrf},
    )
    assert up.status_code == 201
    doc_id = up.json()["id"]

    # Cross-session read/delete blocked
    assert demo_client.get(f"/api/v1/documents/{doc_id}").status_code == 404
    assert (
        demo_client.delete(
            f"/api/v1/documents/{doc_id}",
            headers={"X-CSRF-Token": demo_csrf},
        ).status_code
        == 404
    )

    # Personal session expiry reflects ~2 hours (7200s), strictly shorter than 24h demo TTL
    assert ensure_utc(datetime.fromisoformat(p_sess.json()["expires_at"])) - ensure_utc(
        datetime.fromisoformat(demo_sess.json()["expires_at"])
    ) < timedelta(hours=-20)

    assert (
        personal_client.delete(
            "/api/v1/sessions/current", headers={"X-CSRF-Token": p_csrf}
        ).status_code
        == 200
    )
    assert (
        demo_client.delete(
            "/api/v1/sessions/current", headers={"X-CSRF-Token": demo_csrf}
        ).status_code
        == 200
    )


def test_personal_limits_pages_chunks_size_and_stricter_global_clamp(tmp_path: Path) -> None:
    app, _ = _build_p4_app(
        tmp_path / "limits",
        personal_workspace_enabled=True,
        personal_max_chunks_per_doc=3,
        max_upload_bytes=1024 * 1024,  # Stricter 1 MiB global ceiling overrides 2 MiB personal!
    )
    with TestClient(app) as client:  # type: ignore[arg-type]
        sess = client.post("/api/v1/sessions", json={"mode": "personal"}).json()
        csrf = sess["csrf_token"]
        assert sess["max_upload_bytes"] == 1024 * 1024

        # 1. File > 1 MiB rejected with 413
        oversized = b"%PDF-1.4\n" + (b"x" * (1024 * 1024 + 64))
        assert (
            client.post(
                "/api/v1/documents",
                files={"file": ("big.pdf", oversized, "application/pdf")},
                headers={"X-CSRF-Token": csrf},
            ).status_code
            == 413
        )

        # 2. > 20 pages rejected with 422 PAGE_LIMIT_EXCEEDED
        twenty_one_pages = make_digital_pdf_bytes([f"Page {i} text content." for i in range(21)])
        r_pages = client.post(
            "/api/v1/documents",
            files={"file": ("many_pages.pdf", twenty_one_pages, "application/pdf")},
            headers={"X-CSRF-Token": csrf},
        )
        assert r_pages.status_code == 422
        assert r_pages.json()["error_code"] == "PAGE_LIMIT_EXCEEDED"

        # 3. > 3 chunks rejected with 422 CHUNK_LIMIT_EXCEEDED
        four_pages = make_digital_pdf_bytes([f"Unique page {i} study section." for i in range(4)])
        r_chunks = client.post(
            "/api/v1/documents",
            files={"file": ("many_chunks.pdf", four_pages, "application/pdf")},
            headers={"X-CSRF-Token": csrf},
        )
        assert r_chunks.status_code == 422
        assert r_chunks.json()["error_code"] == "CHUNK_LIMIT_EXCEEDED"

        # 4. Two valid docs allowed, 3rd doc rejected (personal limit = 2)
        for idx in range(2):
            ok_pdf = make_digital_pdf_bytes([f"Valid personal doc {idx} content."])
            r_ok = client.post(
                "/api/v1/documents",
                files={"file": (f"ok_{idx}.pdf", ok_pdf, "application/pdf")},
                headers={"X-CSRF-Token": csrf},
            )
            assert r_ok.status_code == 201

        third_pdf = make_digital_pdf_bytes(["Third valid personal doc blocked."])
        r_third = client.post(
            "/api/v1/documents",
            files={"file": ("ok_2.pdf", third_pdf, "application/pdf")},
            headers={"X-CSRF-Token": csrf},
        )
        assert r_third.status_code == 422
        assert r_third.json()["error_code"] == "DOCUMENT_QUOTA_EXCEEDED"


def test_personal_invalid_files_and_indexing_retry_recovery(tmp_path: Path) -> None:
    app, _ = _build_p4_app(tmp_path, personal_workspace_enabled=True)
    with TestClient(app) as client:  # type: ignore[arg-type]
        sess = client.post("/api/v1/sessions", json={"mode": "personal"}).json()
        csrf = sess["csrf_token"]

        assert (
            client.post(
                "/api/v1/documents",
                files={"file": ("notes.txt", b"hello", "text/plain")},
                headers={"X-CSRF-Token": csrf},
            ).status_code
            == 415
        )
        assert (
            client.post(
                "/api/v1/documents",
                files={"file": ("bad.pdf", b"%PDF-1.7\ncorrupt-payload", "application/pdf")},
                headers={"X-CSRF-Token": csrf},
            ).status_code
            == 422
        )
        assert (
            client.post(
                "/api/v1/documents",
                files={"file": ("enc.pdf", make_encrypted_pdf_bytes(), "application/pdf")},
                headers={"X-CSRF-Token": csrf},
            ).status_code
            == 422
        )
        scan_r = client.post(
            "/api/v1/documents",
            files={"file": ("scan.pdf", make_image_only_pdf_bytes(tmp_path), "application/pdf")},
            headers={"X-CSRF-Token": csrf},
        )
        assert scan_r.status_code == 422
        assert scan_r.json()["error_code"] == "OCR_REQUIRED"

        # Upload good PDF, simulate transient indexing failure, then retry indexing cleanly
        valid_pdf = make_digital_pdf_bytes(
            ["Personal study notes: Bayes rule computes posterior probabilities cleanly."]
        )
        up = client.post(
            "/api/v1/documents",
            files={"file": ("bayes.pdf", valid_pdf, "application/pdf")},
            headers={"X-CSRF-Token": csrf},
        )
        assert up.status_code == 201
        doc_id = up.json()["id"]

        original_upsert = app.state.vector_store.upsert_document_chunks
        app.state.vector_store.upsert_document_chunks = lambda *_a, **_k: 0  # partial/fail upsert
        fail_idx = client.post(f"/api/v1/documents/{doc_id}/index", headers={"X-CSRF-Token": csrf})
        assert fail_idx.status_code == 500

        # Restore working upsert and verify retry recovers cleanly to ready
        app.state.vector_store.upsert_document_chunks = original_upsert
        retry_idx = client.post(f"/api/v1/documents/{doc_id}/index", headers={"X-CSRF-Token": csrf})
        assert retry_idx.status_code == 200
        assert retry_idx.json()["status"] == "ready"


def test_personal_ai_limit_and_global_budgets_survive_app_restart(tmp_path: Path) -> None:
    db_url = f"sqlite:///{(tmp_path / 'restart_budget.db').as_posix()}"

    def _new_app(settings_override: dict[str, object] | None = None):
        cfg = {
            "app_env": "test",
            "database_url": db_url,
            "embedding_provider": "fake",
            "llm_provider": "fake",
            "qdrant_mode": "memory",
            "temp_upload_dir": str(tmp_path / "uploads"),
            "personal_workspace_enabled": True,
            "personal_chat_turn_limit": 5,
            "global_max_personal_sessions_per_window": 3,
            "global_max_ingestions_per_window": 3,
            "upload_rate_limit": 50,
            "session_create_rate_limit": 50,
        }
        if settings_override:
            cfg.update(settings_override)
        instance = create_app(Settings(**cfg))  # type: ignore[arg-type]
        Base.metadata.create_all(bind=instance.state.db_engine)
        return instance

    app1 = _new_app()
    with TestClient(app1) as c1:  # type: ignore[arg-type]
        sess1 = c1.post("/api/v1/sessions", json={"mode": "personal"}).json()
        csrf1 = sess1["csrf_token"]
        cookies1 = dict(c1.cookies)

        pdf = make_digital_pdf_bytes(
            ["Eigenvalues satisfy A v = lambda v in linear algebra study notes."]
        )
        up = c1.post(
            "/api/v1/documents",
            files={"file": ("linalg.pdf", pdf, "application/pdf")},
            headers={"X-CSRF-Token": csrf1},
        )
        assert up.status_code == 201
        doc_id = up.json()["id"]
        assert (
            c1.post(
                f"/api/v1/documents/{doc_id}/index", headers={"X-CSRF-Token": csrf1}
            ).status_code
            == 200
        )

        for turn in range(5):
            r = c1.post(
                "/api/v1/chat",
                json={"query": f"Question {turn}: What do eigenvalues satisfy?"},
                headers={"X-CSRF-Token": csrf1},
            )
            assert r.status_code == 200, r.text

        assert c1.get("/api/v1/sessions/current").json()["ai_questions_used"] == 5

    # Simulate fresh process/container restart with empty in-memory SlidingWindowRateLimiter!
    app2 = _new_app()
    with TestClient(app2) as c2:  # type: ignore[arg-type]
        for k, v in cookies1.items():
            c2.cookies.set(k, v)
        # 6th AI turn MUST still fail (429) despite server restart!
        blocked = c2.post(
            "/api/v1/chat",
            json={"query": "Question 6 after restart"},
            headers={"X-CSRF-Token": csrf1},
        )
        assert blocked.status_code == 429
        assert "Retry-After" in blocked.headers

        # Retrieval-only excerpts STILL work even after AI limit is exhausted!
        ret = c2.post(
            "/api/v1/retrieval/search",
            json={"query": "eigenvalues lambda", "retrieval_mode": "hybrid", "top_k": 3},
            headers={"X-CSRF-Token": csrf1},
        )
        assert ret.status_code == 200
        assert len(ret.json()["results"]) >= 1

        # Creating 2 more personal sessions succeeds (total 3 hits global cap),
        # and the 4th attempt MUST fail cleanly with 429 across restarts!
        c2.cookies.clear()
        s2 = c2.post("/api/v1/sessions", json={"mode": "personal"})
        assert s2.status_code == 201
        c2.cookies.clear()
        s3 = c2.post("/api/v1/sessions", json={"mode": "personal"})
        assert s3.status_code == 201
        c2.cookies.clear()
        s4 = c2.post("/api/v1/sessions", json={"mode": "personal"})
        assert s4.status_code == 429
        assert "Retry-After" in s4.headers


def test_consent_and_persistent_global_llm_budget(tmp_path: Path) -> None:
    app, _ = _build_p4_app(
        tmp_path,
        personal_workspace_enabled=True,
        llm_server_outbound_limit=1,
    )
    app.state.llm_provider = _MockExternalGroqProvider()

    with TestClient(app) as client:  # type: ignore[arg-type]
        sess = client.post("/api/v1/sessions", json={"mode": "personal"}).json()
        csrf = sess["csrf_token"]
        pdf = make_digital_pdf_bytes(["Thermodynamics second law involves entropy increase."])
        up = client.post(
            "/api/v1/documents",
            files={"file": ("thermo.pdf", pdf, "application/pdf")},
            headers={"X-CSRF-Token": csrf},
        )
        doc_id = up.json()["id"]
        assert (
            client.post(
                f"/api/v1/documents/{doc_id}/index", headers={"X-CSRF-Token": csrf}
            ).status_code
            == 200
        )

        # Consent required before external Groq provider call
        unconsented = client.post(
            "/api/v1/chat",
            json={"query": "What is entropy?", "external_processing_consented": False},
            headers={"X-CSRF-Token": csrf},
        )
        assert unconsented.status_code == 422
        assert unconsented.json()["error_code"] == "EXTERNAL_PROCESSING_CONSENT_REQUIRED"

        first = client.post(
            "/api/v1/chat",
            json={"query": "What is entropy?", "external_processing_consented": True},
            headers={"X-CSRF-Token": csrf},
        )
        assert first.status_code == 200

        # New session cannot bypass persistent global outbound LLM budget!
        client.cookies.clear()
        sess2 = client.post("/api/v1/sessions", json={"mode": "personal"}).json()
        csrf2 = sess2["csrf_token"]
        up2 = client.post(
            "/api/v1/documents",
            files={"file": ("thermo2.pdf", pdf, "application/pdf")},
            headers={"X-CSRF-Token": csrf2},
        )
        doc2 = up2.json()["id"]
        assert (
            client.post(
                f"/api/v1/documents/{doc2}/index", headers={"X-CSRF-Token": csrf2}
            ).status_code
            == 200
        )

        second = client.post(
            "/api/v1/chat",
            json={
                "query": "Entropy law?",
                "external_processing_consented": True,
                "allow_retrieval_fallback": False,
            },
            headers={"X-CSRF-Token": csrf2},
        )
        assert second.status_code == 429


def test_concurrent_personal_ingestion_backpressure_returns_503(tmp_path: Path) -> None:
    app, _ = _build_p4_app(
        tmp_path,
        personal_workspace_enabled=True,
        max_concurrent_ingestions=1,
    )

    with TestClient(app) as client:  # type: ignore[arg-type]
        s1 = client.post("/api/v1/sessions", json={"mode": "personal"}).json()
        c1 = dict(client.cookies)
        client.cookies.clear()
        s2 = client.post("/api/v1/sessions", json={"mode": "personal"}).json()
        c2 = dict(client.cookies)

        pdf_a = make_digital_pdf_bytes(
            ["Concurrent personal study document alpha contains sufficient text."]
        )
        pdf_b = make_digital_pdf_bytes(
            ["Concurrent personal study document beta contains sufficient text."]
        )

        import time

        orig_parser = app.state.pdf_parser

        async def _slow_parser(*args, **kwargs):
            import asyncio

            await asyncio.sleep(0.35)
            return await orig_parser(*args, **kwargs)

        app.state.pdf_parser = _slow_parser

        def _up(cookies: dict[str, str], csrf: str, name: str, data: bytes) -> int:
            wc = TestClient(app)  # type: ignore[arg-type]
            for k, v in cookies.items():
                wc.cookies.set(k, v)
            return wc.post(
                "/api/v1/documents",
                files={"file": (name, data, "application/pdf")},
                headers={"X-CSRF-Token": csrf},
            ).status_code

        with ThreadPoolExecutor(max_workers=2) as pool:
            f1 = pool.submit(_up, c1, s1["csrf_token"], "a.pdf", pdf_a)
            time.sleep(0.03)
            f2 = pool.submit(_up, c2, s2["csrf_token"], "b.pdf", pdf_b)
            statuses = sorted([f1.result(), f2.result()])
        assert statuses == [201, 503]


def test_disable_personal_workspace_blocks_existing_upload_and_index(tmp_path: Path) -> None:
    app, settings = _build_p4_app(tmp_path, personal_workspace_enabled=True)
    with TestClient(app) as client:
        sess = client.post("/api/v1/sessions", json={"mode": "personal"}).json()
        headers = {"X-CSRF-Token": sess["csrf_token"]}
        pdf = make_digital_pdf_bytes(["Study note for testing the personal workspace switch."])
        first = client.post(
            "/api/v1/documents",
            files={"file": ("original.pdf", pdf, "application/pdf")},
            headers=headers,
        )
        assert first.status_code == 201
        doc_id = first.json()["id"]

        settings.personal_workspace_enabled = False
        second = client.post(
            "/api/v1/documents",
            files={"file": ("other.pdf", pdf, "application/pdf")},
            headers=headers,
        )
        assert second.status_code == 403
        assert second.json()["error_code"] == "PERSONAL_WORKSPACE_DISABLED"
        index = client.post(f"/api/v1/documents/{doc_id}/index", headers=headers)
        assert index.status_code == 403
        assert index.json()["error_code"] == "PERSONAL_WORKSPACE_DISABLED"
        assert client.get(f"/api/v1/documents/{doc_id}").status_code == 200
        assert client.delete("/api/v1/sessions/current", headers=headers).status_code == 200


def test_indexing_attempt_budget_and_idempotent_ready(tmp_path: Path) -> None:
    app, _ = _build_p4_app(
        tmp_path,
        personal_workspace_enabled=True,
        global_max_ingestions_per_window=2,
    )
    with TestClient(app) as client:
        sess = client.post("/api/v1/sessions", json={"mode": "personal"}).json()
        headers = {"X-CSRF-Token": sess["csrf_token"]}
        ids = []
        for i in range(2):
            pdf = make_digital_pdf_bytes([f"Index budget test document {i} contains study text."])
            up = client.post(
                "/api/v1/documents",
                files={"file": (f"study_{i}.pdf", pdf, "application/pdf")},
                headers=headers,
            )
            assert up.status_code == 201
            ids.append(up.json()["id"])

        original_upsert = app.state.vector_store.upsert_document_chunks
        app.state.vector_store.upsert_document_chunks = lambda *_a, **_k: 0
        assert client.post(f"/api/v1/documents/{ids[0]}/index", headers=headers).status_code == 500
        app.state.vector_store.upsert_document_chunks = original_upsert
        assert client.post(f"/api/v1/documents/{ids[0]}/index", headers=headers).status_code == 200
        assert client.post(f"/api/v1/documents/{ids[0]}/index", headers=headers).status_code == 200
        denied = client.post(f"/api/v1/documents/{ids[1]}/index", headers=headers)
        assert denied.status_code == 429
        assert "Retry-After" in denied.headers
        assert client.get(f"/api/v1/documents/{ids[1]}").json()["status"] == "parsed"


def test_constrained_processing_profile_shares_heavy_work_slot(tmp_path: Path) -> None:
    app, _ = _build_p4_app(
        tmp_path,
        personal_workspace_enabled=True,
        max_concurrent_ingestions=1,
        max_concurrent_indexing=1,
    )
    assert app.state.ingestion_semaphore is app.state.indexing_semaphore
    assert app.state.ingestion_semaphore is app.state.retrieval_semaphore
    assert app.state.ingestion_semaphore is app.state.llm_semaphore


def test_p41_capacity_configuration_and_new_session_expiry(tmp_path: Path) -> None:
    app, _ = _build_p4_app(
        tmp_path,
        personal_max_documents_per_session=4,
        personal_max_upload_bytes=3 * 1024 * 1024,
        personal_max_session_storage_bytes=12 * 1024 * 1024,
        personal_max_pdf_pages=30,
        personal_max_chunks_per_doc=60,
        personal_session_ttl_seconds=21600,
        personal_chat_turn_limit=10,
    )
    with TestClient(app) as client:
        personal = client.get("/api/v1/sessions/capabilities").json()["personal_limits"]
        assert personal == {
            "max_documents": 4,
            "max_upload_bytes": 3 * 1024 * 1024,
            "max_storage_bytes": 12 * 1024 * 1024,
            "max_pdf_pages": 30,
            "max_chunks_per_doc": 60,
            "ttl_seconds": 21600,
            "max_ai_questions": 10,
        }
        session = client.post("/api/v1/sessions", json={"mode": "personal"}).json()
        expiry = datetime.fromisoformat(session["expires_at"])
        remaining = (ensure_utc(expiry) - ensure_utc(datetime.now().astimezone())).total_seconds()
        assert 21595 <= remaining <= 21600
