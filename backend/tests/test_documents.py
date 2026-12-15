"""End-to-end deterministic tests for secure PDF upload, isolation, quotas, and cleanup."""

import asyncio
import sys
from datetime import timedelta
from pathlib import Path

import httpx
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from backend.app.core.config import Settings
from backend.app.ingestion.pdf_parser import ParsedPdfResult, parse_pdf_isolated
from backend.app.main import create_app
from backend.app.storage.database import Base
from backend.app.storage.models import DocumentChunkRecord, DocumentRecord, SessionRecord, utc_now
from backend.tests.pdf_fixtures import (
    make_digital_pdf_bytes,
    make_encrypted_pdf_bytes,
    make_image_only_pdf_bytes,
)


def _build_docs_app(
    tmp_path: Path,
    *,
    max_upload_bytes: int = 10 * 1024 * 1024,
    max_multipart_overhead_bytes: int = 256 * 1024,
    max_documents_per_session: int = 5,
    max_failed_documents_per_session: int = 5,
    max_session_storage_bytes: int = 25 * 1024 * 1024,
    max_pdf_pages: int = 100,
    upload_rate_limit: int = 20,
    max_concurrent_ingestions: int = 2,
    parser_timeout_seconds: int = 15,
    stale_processing_timeout_seconds: int = 120,
    pdf_parser: object | None = None,
) -> tuple[object, Settings, Path]:
    db_path = tmp_path / "docs_test.db"
    upload_dir = tmp_path / "uploads"
    settings = Settings(
        app_env="test",
        database_url=f"sqlite:///{db_path.as_posix()}",
        temp_upload_dir=str(upload_dir),
        max_upload_bytes=max_upload_bytes,
        max_multipart_overhead_bytes=max_multipart_overhead_bytes,
        max_documents_per_session=max_documents_per_session,
        max_failed_documents_per_session=max_failed_documents_per_session,
        max_session_storage_bytes=max_session_storage_bytes,
        max_pdf_pages=max_pdf_pages,
        upload_rate_limit=upload_rate_limit,
        rate_limit_window_seconds=60,
        max_concurrent_ingestions=max_concurrent_ingestions,
        parser_timeout_seconds=parser_timeout_seconds,
        stale_processing_timeout_seconds=stale_processing_timeout_seconds,
    )
    app = create_app(settings, pdf_parser=pdf_parser)  # type: ignore[arg-type]
    Base.metadata.create_all(bind=app.state.db_engine)
    return app, settings, upload_dir


def _create_session_headers(client: TestClient) -> dict[str, str]:
    resp = client.post("/api/v1/sessions")
    assert resp.status_code == 201
    return {"X-CSRF-Token": resp.json()["csrf_token"]}


def test_upload_valid_pdf_lifecycle_chunks_and_temp_cleanup(tmp_path: Path) -> None:
    app, _, upload_dir = _build_docs_app(tmp_path)
    pdf_bytes = make_digital_pdf_bytes(
        [
            "Page 1 synthetic content about CS204-FICT architecture and page boundaries.",
            "Page 2 synthetic content covering BM25 scoring and citation checks.",
        ]
    )

    with TestClient(app) as client:  # type: ignore[arg-type]
        headers = _create_session_headers(client)
        upload = client.post(
            "/api/v1/documents",
            files={"file": ("../evil/lecture_notes.pdf", pdf_bytes, "application/pdf")},
            headers=headers,
        )
        assert upload.status_code == 201
        doc = upload.json()
        assert doc["status"] == "parsed"
        assert doc["filename"] == "lecture_notes.pdf"
        assert doc["page_count"] == 2
        assert doc["chunk_count"] >= 2

        listed = client.get("/api/v1/documents")
        assert listed.status_code == 200
        assert listed.json()["total"] == 1

        chunks_resp = client.get(f"/api/v1/documents/{doc['id']}/chunks")
        assert chunks_resp.status_code == 200
        chunk_items = chunks_resp.json()["items"]
        assert len(chunk_items) == doc["chunk_count"]
        assert {c["page_number"] for c in chunk_items} == {1, 2}

        page2_chunks = client.get(f"/api/v1/documents/{doc['id']}/chunks?page_number=2")
        assert page2_chunks.status_code == 200
        assert all(c["page_number"] == 2 for c in page2_chunks.json()["items"])

    # Guaranteed temporary-file cleanup
    assert not list(upload_dir.glob("*"))


def test_cross_session_document_and_chunk_isolation_and_dedup(tmp_path: Path) -> None:
    app, _, _ = _build_docs_app(tmp_path)
    pdf_bytes = make_digital_pdf_bytes(["Shared synthetic lecture text across sessions."])

    with (
        TestClient(app) as client_a,  # type: ignore[arg-type]
        TestClient(app) as client_b,  # type: ignore[arg-type]
    ):
        headers_a = _create_session_headers(client_a)
        headers_b = _create_session_headers(client_b)

        upload_a = client_a.post(
            "/api/v1/documents",
            files={"file": ("notes.pdf", pdf_bytes, "application/pdf")},
            headers=headers_a,
        )
        assert upload_a.status_code == 201
        doc_a_id = upload_a.json()["id"]

        # Same-session duplicate rejected with 409
        dup_a = client_a.post(
            "/api/v1/documents",
            files={"file": ("notes_copy.pdf", pdf_bytes, "application/pdf")},
            headers=headers_a,
        )
        assert dup_a.status_code == 409
        assert dup_a.json()["error_code"] == "DUPLICATE_DOCUMENT"

        # Session B cannot see, query, or delete Session A's document (uniform 404)
        assert client_b.get("/api/v1/documents").json()["total"] == 0
        assert client_b.get(f"/api/v1/documents/{doc_a_id}").status_code == 404
        assert client_b.get(f"/api/v1/documents/{doc_a_id}/chunks").status_code == 404
        assert (
            client_b.delete(f"/api/v1/documents/{doc_a_id}", headers=headers_b).status_code == 404
        )

        # Session B uploading identical bytes succeeds independently without leaking A
        upload_b = client_b.post(
            "/api/v1/documents",
            files={"file": ("notes.pdf", pdf_bytes, "application/pdf")},
            headers=headers_b,
        )
        assert upload_b.status_code == 201
        assert upload_b.json()["id"] != doc_a_id


def test_upload_rejects_oversized_multipart_and_files_before_buffering(tmp_path: Path) -> None:
    app, _, upload_dir = _build_docs_app(
        tmp_path,
        max_upload_bytes=1024,
        max_multipart_overhead_bytes=512,
    )
    large_payload = b"%PDF-1.7\n" + (b"A" * 4096)

    with TestClient(app) as client:  # type: ignore[arg-type]
        headers = _create_session_headers(client)
        resp = client.post(
            "/api/v1/documents",
            files={"file": ("huge.pdf", large_payload, "application/pdf")},
            headers=headers,
        )
        assert resp.status_code == 413
        assert resp.json()["error_code"] == "PAYLOAD_TOO_LARGE"

    assert not list(upload_dir.glob("*"))


def test_upload_rejects_unsupported_and_disguised_files(tmp_path: Path) -> None:
    app, _, upload_dir = _build_docs_app(tmp_path)
    with TestClient(app) as client:  # type: ignore[arg-type]
        headers = _create_session_headers(client)

        txt_resp = client.post(
            "/api/v1/documents",
            files={"file": ("notes.txt", b"plain text", "text/plain")},
            headers=headers,
        )
        assert txt_resp.status_code == 415
        assert txt_resp.json()["error_code"] == "UNSUPPORTED_FILE_TYPE"

        fake_pdf = client.post(
            "/api/v1/documents",
            files={"file": ("disguised.pdf", b"<html>not a pdf</html>", "application/pdf")},
            headers=headers,
        )
        assert fake_pdf.status_code == 415
        assert fake_pdf.json()["error_code"] == "INVALID_PDF_SIGNATURE"

    assert not list(upload_dir.glob("*"))


def test_upload_persists_failed_state_for_malformed_encrypted_and_scanned_pdfs(
    tmp_path: Path,
) -> None:
    app, _, upload_dir = _build_docs_app(tmp_path)
    with TestClient(app) as client:  # type: ignore[arg-type]
        headers = _create_session_headers(client)

        malformed = client.post(
            "/api/v1/documents",
            files={"file": ("bad.pdf", b"%PDF-1.7\nbroken", "application/pdf")},
            headers=headers,
        )
        assert malformed.status_code == 422
        assert malformed.json()["error_code"] == "MALFORMED_PDF"

        encrypted = client.post(
            "/api/v1/documents",
            files={"file": ("enc.pdf", make_encrypted_pdf_bytes(), "application/pdf")},
            headers=headers,
        )
        assert encrypted.status_code == 422
        assert encrypted.json()["error_code"] == "PDF_ENCRYPTED"

        scanned = client.post(
            "/api/v1/documents",
            files={"file": ("scan.pdf", make_image_only_pdf_bytes(tmp_path), "application/pdf")},
            headers=headers,
        )
        assert scanned.status_code == 422
        assert scanned.json()["error_code"] == "OCR_REQUIRED"

        docs = client.get("/api/v1/documents").json()["items"]
        assert len(docs) == 3
        assert {d["error_code"] for d in docs} == {"MALFORMED_PDF", "PDF_ENCRYPTED", "OCR_REQUIRED"}
        assert all(d["status"] == "failed" for d in docs)

    assert not list(upload_dir.glob("*"))


def test_upload_parser_timeout_kills_worker_and_cleans_temp_file(tmp_path: Path) -> None:
    async def slow_subprocess_parser(pdf_path: Path, **kwargs: object) -> ParsedPdfResult:
        return await parse_pdf_isolated(
            pdf_path,
            max_pages=int(kwargs["max_pages"]),  # type: ignore[arg-type]
            max_extracted_chars=int(kwargs["max_extracted_chars"]),  # type: ignore[arg-type]
            timeout_seconds=1,
            worker_cmd=[sys.executable, "-c", "import time; time.sleep(10)"],
        )

    app, _, upload_dir = _build_docs_app(tmp_path, pdf_parser=slow_subprocess_parser)
    pdf_bytes = make_digital_pdf_bytes(["Valid synthetic text."])

    with TestClient(app) as client:  # type: ignore[arg-type]
        headers = _create_session_headers(client)
        resp = client.post(
            "/api/v1/documents",
            files={"file": ("slow.pdf", pdf_bytes, "application/pdf")},
            headers=headers,
        )
        assert resp.status_code == 504
        assert resp.json()["error_code"] == "PARSER_TIMEOUT"
        docs = client.get("/api/v1/documents").json()["items"]
        assert docs[0]["status"] == "failed"
        assert docs[0]["error_code"] == "PARSER_TIMEOUT"

    assert not list(upload_dir.glob("*"))


def test_transaction_rollback_on_chunk_persistence_failure(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    app, _, _ = _build_docs_app(tmp_path)
    pdf_bytes = make_digital_pdf_bytes(["Valid synthetic content for rollback test."])

    with TestClient(app) as client:  # type: ignore[arg-type]
        headers = _create_session_headers(client)

        from backend.app.api.routes import documents as doc_routes

        def bad_chunker(*_args: object, **_kwargs: object) -> list[object]:
            raise RuntimeError("Simulated persistence failure")

        monkeypatch.setattr(doc_routes, "chunk_pages", bad_chunker)

        resp = client.post(
            "/api/v1/documents",
            files={"file": ("rollback.pdf", pdf_bytes, "application/pdf")},
            headers=headers,
        )
        assert resp.status_code == 500
        with app.state.db_session_factory() as db:  # type: ignore[attr-defined]
            doc = db.scalar(select(DocumentRecord))
            assert doc is not None
            assert doc.status == "failed"
            assert doc.error_code == "INGESTION_FAILED"
            assert db.scalar(select(DocumentChunkRecord)) is None


def test_document_and_session_deletion_cascade_chunks(tmp_path: Path) -> None:
    app, _, _ = _build_docs_app(tmp_path)
    pdf_1 = make_digital_pdf_bytes(["First synthetic document page one."])
    pdf_2 = make_digital_pdf_bytes(["Second synthetic document page one."])

    with TestClient(app) as client:  # type: ignore[arg-type]
        headers = _create_session_headers(client)
        d1 = client.post(
            "/api/v1/documents",
            files={"file": ("d1.pdf", pdf_1, "application/pdf")},
            headers=headers,
        ).json()["id"]
        d2 = client.post(
            "/api/v1/documents",
            files={"file": ("d2.pdf", pdf_2, "application/pdf")},
            headers=headers,
        ).json()["id"]

        del_1 = client.delete(f"/api/v1/documents/{d1}", headers=headers)
        assert del_1.status_code == 200
        assert client.get(f"/api/v1/documents/{d1}").status_code == 404
        assert client.get(f"/api/v1/documents/{d2}").status_code == 200

        del_session = client.delete("/api/v1/sessions/current", headers=headers)
        assert del_session.status_code == 200

        with app.state.db_session_factory() as db:  # type: ignore[attr-defined]
            assert db.scalar(select(DocumentRecord)) is None
            assert db.scalar(select(DocumentChunkRecord)) is None


def test_session_document_quota_and_upload_rate_limit(tmp_path: Path) -> None:
    app, _, _ = _build_docs_app(tmp_path, max_documents_per_session=2, upload_rate_limit=5)
    with TestClient(app) as client:  # type: ignore[arg-type]
        headers = _create_session_headers(client)
        for idx in range(2):
            pdf = make_digital_pdf_bytes([f"Synthetic unique doc {idx} content."])
            r = client.post(
                "/api/v1/documents",
                files={"file": (f"doc_{idx}.pdf", pdf, "application/pdf")},
                headers=headers,
            )
            assert r.status_code == 201

        third_pdf = make_digital_pdf_bytes(["Synthetic unique doc 2 content."])
        quota_resp = client.post(
            "/api/v1/documents",
            files={"file": ("doc_2.pdf", third_pdf, "application/pdf")},
            headers=headers,
        )
        assert quota_resp.status_code == 422
        assert quota_resp.json()["error_code"] == "DOCUMENT_QUOTA_EXCEEDED"


def test_upload_rate_limit_enforced(tmp_path: Path) -> None:
    app, _, _ = _build_docs_app(tmp_path, upload_rate_limit=1)
    with TestClient(app) as client:  # type: ignore[arg-type]
        headers = _create_session_headers(client)
        p1 = make_digital_pdf_bytes(["First unique pdf for rate limit."])
        p2 = make_digital_pdf_bytes(["Second unique pdf for rate limit."])
        assert (
            client.post(
                "/api/v1/documents",
                files={"file": ("p1.pdf", p1, "application/pdf")},
                headers=headers,
            ).status_code
            == 201
        )
        limited = client.post(
            "/api/v1/documents",
            files={"file": ("p2.pdf", p2, "application/pdf")},
            headers=headers,
        )
        assert limited.status_code == 429
        assert limited.json()["error_code"] == "RATE_LIMIT_EXCEEDED"


@pytest.mark.anyio
async def test_ingestion_concurrency_limit_rejects_excess_simultaneous_uploads(
    tmp_path: Path,
) -> None:
    started = asyncio.Event()
    release = asyncio.Event()

    async def blocking_parser(_pdf_path: Path, **_kwargs: object) -> ParsedPdfResult:
        started.set()
        await release.wait()
        from backend.app.ingestion.pdf_parser import ExtractedPage

        return ParsedPdfResult(
            page_count=1,
            extracted_char_count=32,
            pages=[ExtractedPage(page_number=1, text="Synthetic blocked parser output.")],
        )

    app, _, _ = _build_docs_app(
        tmp_path,
        max_concurrent_ingestions=1,
        pdf_parser=blocking_parser,
    )
    pdf1 = make_digital_pdf_bytes(["First concurrent upload."])
    pdf2 = make_digital_pdf_bytes(["Second concurrent upload."])

    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as ac:
        sess = await ac.post("/api/v1/sessions")
        csrf = sess.json()["csrf_token"]

        t1 = asyncio.create_task(
            ac.post(
                "/api/v1/documents",
                files={"file": ("c1.pdf", pdf1, "application/pdf")},
                headers={"X-CSRF-Token": csrf},
            )
        )
        await started.wait()

        r2 = await ac.post(
            "/api/v1/documents",
            files={"file": ("c2.pdf", pdf2, "application/pdf")},
            headers={"X-CSRF-Token": csrf},
        )
        assert r2.status_code == 503
        assert r2.json()["error_code"] == "INGESTION_BUSY"

        release.set()
        r1 = await t1
        assert r1.status_code == 201


def test_failed_document_retention_is_bounded_and_allows_valid_uploads(tmp_path: Path) -> None:
    app, _, _ = _build_docs_app(
        tmp_path,
        max_documents_per_session=2,
        max_failed_documents_per_session=2,
        upload_rate_limit=20,
    )
    with TestClient(app) as client:  # type: ignore[arg-type]
        headers = _create_session_headers(client)
        for idx in range(4):
            bad_bytes = f"%PDF-1.7\ncorrupt-{idx}".encode()
            r = client.post(
                "/api/v1/documents",
                files={"file": (f"bad_{idx}.pdf", bad_bytes, "application/pdf")},
                headers=headers,
            )
            assert r.status_code == 422

        listed = client.get("/api/v1/documents").json()["items"]
        assert len(listed) == 2
        assert all(d["status"] == "failed" for d in listed)

        good_pdf = make_digital_pdf_bytes(["Valid synthetic document after bounded failures."])
        ok_resp = client.post(
            "/api/v1/documents",
            files={"file": ("good.pdf", good_pdf, "application/pdf")},
            headers=headers,
        )
        assert ok_resp.status_code == 201


def test_startup_recovers_stale_parsing_documents(tmp_path: Path) -> None:
    app, settings, _ = _build_docs_app(tmp_path, stale_processing_timeout_seconds=30)
    with app.state.db_session_factory() as db:  # type: ignore[attr-defined]
        sess = SessionRecord(
            token_hash="a" * 64,
            csrf_token="csrf",
            created_at=utc_now(),
            expires_at=utc_now() + timedelta(hours=1),
            last_seen_at=utc_now(),
        )
        db.add(sess)
        db.flush()
        stale_doc = DocumentRecord(
            session_id=sess.id,
            filename="interrupted.pdf",
            content_type="application/pdf",
            content_sha256="b" * 64,
            file_size_bytes=512,
            status="parsing",
            created_at=utc_now() - timedelta(minutes=10),
            updated_at=utc_now() - timedelta(minutes=10),
        )
        db.add(stale_doc)
        db.commit()
        stale_id = stale_doc.id

    app2 = create_app(settings)
    with TestClient(app2):
        with app2.state.db_session_factory() as db:
            recovered = db.scalar(select(DocumentRecord).where(DocumentRecord.id == stale_id))
            assert recovered is not None
            assert recovered.status == "failed"
            assert recovered.error_code == "INTERRUPTED_PROCESSING"


@pytest.mark.anyio
async def test_delete_during_parsing_does_not_resurrect_document(tmp_path: Path) -> None:
    parsing_started = asyncio.Event()
    allow_finish = asyncio.Event()

    async def slow_parser(_pdf_path: Path, **_kwargs: object) -> ParsedPdfResult:
        parsing_started.set()
        await allow_finish.wait()
        from backend.app.ingestion.pdf_parser import ExtractedPage

        return ParsedPdfResult(
            page_count=1,
            extracted_char_count=30,
            pages=[ExtractedPage(page_number=1, text="Synthetic content deleted mid-parse.")],
        )

    app, _, upload_dir = _build_docs_app(tmp_path, pdf_parser=slow_parser)
    pdf_bytes = make_digital_pdf_bytes(["Delete race test synthetic page."])
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as ac:
        sess = await ac.post("/api/v1/sessions")
        csrf = sess.json()["csrf_token"]

        upload_task = asyncio.create_task(
            ac.post(
                "/api/v1/documents",
                files={"file": ("race.pdf", pdf_bytes, "application/pdf")},
                headers={"X-CSRF-Token": csrf},
            )
        )
        await parsing_started.wait()
        docs = (await ac.get("/api/v1/documents")).json()["items"]
        assert len(docs) == 1
        doc_id = docs[0]["id"]

        del_resp = await ac.delete(
            f"/api/v1/documents/{doc_id}",
            headers={"X-CSRF-Token": csrf},
        )
        assert del_resp.status_code == 200

        allow_finish.set()
        upload_resp = await upload_task
        assert upload_resp.status_code == 404
        assert (await ac.get("/api/v1/documents")).json()["total"] == 0
        with app.state.db_session_factory() as db:  # type: ignore[attr-defined]
            assert db.scalar(select(DocumentChunkRecord)) is None

    assert not list(upload_dir.glob("*"))
    assert app.state.ingestion_semaphore._value == 2  # type: ignore[attr-defined]
