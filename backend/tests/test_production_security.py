"""Tests for production public backend hardening: proxy shared secret and demo-only upload gates."""

import hashlib
from pathlib import Path

from fastapi.testclient import TestClient
from pydantic import SecretStr

from backend.app.core.config import Settings
from backend.app.ingestion.pdf_parser import ExtractedPage, ParsedPdfResult
from backend.app.main import create_app
from backend.app.storage.database import Base
from backend.app.storage.vector_store import QdrantVectorStore
from backend.tests.pdf_fixtures import make_digital_pdf_bytes


def test_proxy_shared_secret_blocks_direct_api_access_but_allows_health(tmp_path: Path) -> None:
    settings = Settings(
        app_env="test",
        database_url=f"sqlite:///{(tmp_path / 'proxy_auth.db').as_posix()}",
        temp_upload_dir=str(tmp_path / "uploads"),
        embedding_provider="fake",
        llm_provider="fake",
        qdrant_mode="memory",
        proxy_shared_secret=SecretStr("top-secret-bff-token-1234567890"),
    )
    app = create_app(
        settings=settings,
        vector_store=QdrantVectorStore(mode="memory", dimensions=384),
    )
    Base.metadata.create_all(bind=app.state.db_engine)

    with TestClient(app) as client:
        assert client.get("/health").status_code == 200
        assert client.get("/ready").status_code == 200

        blocked = client.post("/api/v1/sessions")
        assert blocked.status_code == 403
        assert blocked.json()["error_code"] == "FORBIDDEN_DIRECT_ACCESS"
        assert blocked.headers.get("X-Request-ID")

        allowed = client.post(
            "/api/v1/sessions",
            headers={"X-TutorGPT-Proxy-Secret": "top-secret-bff-token-1234567890"},
        )
        assert allowed.status_code == 201


def test_public_demo_only_mode_blocks_arbitrary_uploads_but_allows_allowlisted_hashes(
    tmp_path: Path,
) -> None:
    sample_pdf = make_digital_pdf_bytes(["Allowed synthetic demo page one content for TutorGPT."])
    other_pdf = make_digital_pdf_bytes(["Arbitrary unapproved user PDF content."])

    allowed_sha = hashlib.sha256(sample_pdf).hexdigest()
    settings = Settings(
        app_env="test",
        database_url=f"sqlite:///{(tmp_path / 'demo_only.db').as_posix()}",
        temp_upload_dir=str(tmp_path / "uploads"),
        embedding_provider="fake",
        llm_provider="fake",
        qdrant_mode="memory",
        public_demo_only_mode=True,
        public_demo_allowed_sha256s=[allowed_sha],
    )

    async def _fake_parser(path: Path, **_kwargs: object) -> ParsedPdfResult:
        del path
        return ParsedPdfResult(
            page_count=1,
            extracted_char_count=55,
            pages=[ExtractedPage(page_number=1, text="Allowed synthetic demo content.")],
        )

    app = create_app(
        settings=settings,
        pdf_parser=_fake_parser,
        vector_store=QdrantVectorStore(mode="memory", dimensions=384),
    )
    Base.metadata.create_all(bind=app.state.db_engine)

    with TestClient(app) as client:
        sess = client.post("/api/v1/sessions")
        assert sess.status_code == 201
        csrf = sess.json()["csrf_token"]

        rejected = client.post(
            "/api/v1/documents",
            headers={"X-CSRF-Token": csrf},
            files={"file": ("arbitrary.pdf", other_pdf, "application/pdf")},
        )
        assert rejected.status_code == 403
        assert rejected.json()["error_code"] == "PUBLIC_SYNTHETIC_DEMO_ONLY"

        accepted = client.post(
            "/api/v1/documents",
            headers={"X-CSRF-Token": csrf},
            files={"file": ("demo.pdf", sample_pdf, "application/pdf")},
        )
        assert accepted.status_code == 201


def test_default_public_demo_allowed_sha256s_match_synthetic_corpus_files() -> None:
    repo_root = Path(__file__).resolve().parents[2]
    data_dir = repo_root / "data" / "samples"
    frontend_dir = repo_root / "frontend" / "samples"
    expected_names = [
        "cs204_benchmark_guide.pdf",
        "cs204_lecture_notes.pdf",
        "cs204_syllabus.pdf",
        "untrusted_injection_sample.pdf",
    ]

    data_hashes = {
        hashlib.sha256((data_dir / name).read_bytes()).hexdigest() for name in expected_names
    }
    frontend_hashes = {
        hashlib.sha256((frontend_dir / name).read_bytes()).hexdigest() for name in expected_names
    }
    configured_hashes = set(Settings().public_demo_allowed_sha256s)

    assert len(data_hashes) == 4
    assert data_hashes == frontend_hashes
    assert configured_hashes == data_hashes
