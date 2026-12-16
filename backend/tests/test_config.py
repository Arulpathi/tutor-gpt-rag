"""Tests for application configuration validation."""

import pytest
from pydantic import SecretStr, ValidationError

from backend.app.core.config import Settings


def test_default_settings_load_cleanly() -> None:
    settings = Settings()
    assert settings.app_name == "TutorGPT"
    assert settings.app_env == "development"
    assert settings.max_upload_bytes == 10 * 1024 * 1024
    assert settings.max_pdf_pages == 100
    assert settings.embedding_model == "BAAI/bge-small-en-v1.5"


def test_allowed_origins_parses_comma_separated_string() -> None:
    settings = Settings(allowed_origins="https://app.example.com, http://localhost:3000")
    assert settings.allowed_origins == ["https://app.example.com", "http://localhost:3000"]


def test_allowed_origins_parses_json_array_string() -> None:
    settings = Settings(allowed_origins='["https://a.example.com", "https://b.example.com"]')
    assert settings.allowed_origins == ["https://a.example.com", "https://b.example.com"]


def test_invalid_database_url_rejected() -> None:
    with pytest.raises(ValidationError):
        Settings(database_url="mysql://user:pass@localhost:3306/db")
    with pytest.raises(ValidationError):
        Settings(database_url="postgresql+psycopg2://user:pass@localhost:5432/db")


def test_postgres_urls_normalize_to_psycopg_driver() -> None:
    s1 = Settings(database_url="postgres://user:pass@localhost:5433/tutorgpt")
    s2 = Settings(database_url="postgresql://user:pass@localhost:5433/tutorgpt")
    s3 = Settings(database_url="postgresql+psycopg://user:pass@localhost:5433/tutorgpt")
    assert s1.database_url == "postgresql+psycopg://user:pass@localhost:5433/tutorgpt"
    assert s2.database_url == "postgresql+psycopg://user:pass@localhost:5433/tutorgpt"
    assert s3.database_url == "postgresql+psycopg://user:pass@localhost:5433/tutorgpt"


def test_invalid_upload_limits_rejected() -> None:
    with pytest.raises(ValidationError):
        Settings(max_upload_bytes=0)
    with pytest.raises(ValidationError):
        Settings(max_pdf_pages=-5)


def test_production_requires_strong_session_secret() -> None:
    with pytest.raises(ValidationError):
        Settings(app_env="production", session_secret=None)
    with pytest.raises(ValidationError):
        Settings(app_env="production", session_secret=SecretStr("short"))


def test_production_rejects_wildcard_cors_origin() -> None:
    with pytest.raises(ValidationError):
        Settings(
            app_env="production",
            session_secret=SecretStr("a_very_strong_random_session_secret_value_123456"),
            allowed_origins="*",
        )


def test_production_requires_secure_cookies() -> None:
    with pytest.raises(ValidationError):
        Settings(
            app_env="production",
            session_secret=SecretStr("a_very_strong_random_session_secret_value_123456"),
            allowed_origins="https://tutorgpt.example.com",
            session_cookie_secure=False,
        )


def test_production_accepts_valid_secret_and_origins() -> None:
    settings = Settings(
        app_env="production",
        session_secret=SecretStr("a_very_strong_random_session_secret_value_123456"),
        proxy_shared_secret=SecretStr("a_very_strong_proxy_shared_secret_value_123"),
        database_url="postgres://user:pass@ep-neon.us-east-2.aws.neon.tech/neondb?sslmode=require",
        qdrant_mode="remote",
        qdrant_url="https://cluster.example.cloud.qdrant.io:6333",
        qdrant_api_key=SecretStr("qdrant-cloud-api-key-value"),
        readiness_check_db=True,
        readiness_check_qdrant=True,
        allowed_origins="https://tutorgpt.example.com",
        session_cookie_secure=True,
    )
    assert settings.app_env == "production"
    assert settings.allowed_origins == ["https://tutorgpt.example.com"]
    assert settings.session_cookie_secure is True
    assert settings.database_url.startswith("postgresql+psycopg://")


def test_production_rejects_sqlite_fallback() -> None:
    with pytest.raises(ValidationError):
        Settings(
            app_env="production",
            session_secret=SecretStr("a_very_strong_random_session_secret_value_123456"),
            proxy_shared_secret=SecretStr("a_very_strong_proxy_shared_secret_value_123"),
            qdrant_mode="remote",
            qdrant_api_key=SecretStr("qdrant-key"),
            readiness_check_db=True,
            readiness_check_qdrant=True,
            database_url="sqlite:///./tutorgpt.db",
            allowed_origins="https://tutorgpt.example.com",
            session_cookie_secure=True,
        )


def test_production_requires_remote_qdrant_readiness_and_proxy_secret() -> None:
    common = {
        "app_env": "production",
        "session_secret": SecretStr("a_very_strong_random_session_secret_value_123456"),
        "database_url": "postgresql+psycopg://u:p@db.example.com/app",
        "allowed_origins": "https://tutorgpt.example.com",
        "session_cookie_secure": True,
    }
    # Missing Qdrant API key
    with pytest.raises(ValidationError):
        Settings(
            **common,
            proxy_shared_secret=SecretStr("a_very_strong_proxy_shared_secret_value_123"),
            qdrant_mode="remote",
            qdrant_api_key=None,
            readiness_check_db=True,
            readiness_check_qdrant=True,
        )
    # Disabled readiness check
    with pytest.raises(ValidationError):
        Settings(
            **common,
            proxy_shared_secret=SecretStr("a_very_strong_proxy_shared_secret_value_123"),
            qdrant_mode="remote",
            qdrant_api_key=SecretStr("qdrant-key"),
            readiness_check_db=False,
            readiness_check_qdrant=True,
        )
    # Missing proxy shared secret
    with pytest.raises(ValidationError):
        Settings(
            **common,
            proxy_shared_secret=None,
            qdrant_mode="remote",
            qdrant_api_key=SecretStr("qdrant-key"),
            readiness_check_db=True,
            readiness_check_qdrant=True,
        )


def test_require_proxy_shared_secret_validation() -> None:
    with pytest.raises(ValidationError):
        Settings(require_proxy_shared_secret=True, proxy_shared_secret=SecretStr("short"))


def test_p1b_embedding_qdrant_and_retrieval_defaults() -> None:
    settings = Settings()
    assert settings.embedding_provider == "fastembed"
    assert settings.embedding_dimensions == 384
    assert settings.embedding_batch_size == 16
    assert settings.model_max_input_tokens == 512
    assert settings.qdrant_mode == "remote"
    assert settings.qdrant_collection == "tutorgpt_chunks"
    assert settings.retrieval_candidate_k == 20
    assert settings.retrieval_default_top_k == 5
    assert settings.retrieval_rrf_k == 60


def test_chunk_overlap_must_be_less_than_target() -> None:
    with pytest.raises(ValidationError):
        Settings(chunk_target_tokens=128, chunk_overlap_tokens=128)


def test_pgvector_production_allows_missing_qdrant_and_rejects_sqlite() -> None:
    prod_pgvec = Settings(
        app_env="production",
        vector_store_provider="pgvector",
        session_secret=SecretStr("a_very_strong_random_session_secret_value_123456"),
        proxy_shared_secret=SecretStr("a_very_strong_proxy_shared_secret_value_123"),
        database_url="postgres://user:pass@ep-neon.us-east-2.aws.neon.tech/neondb?sslmode=require",
        readiness_check_db=True,
        readiness_check_qdrant=False,
        qdrant_api_key=None,
        allowed_origins="https://tutorgpt.example.com",
        session_cookie_secure=True,
    )
    assert prod_pgvec.vector_store_provider == "pgvector"
    assert prod_pgvec.vector_collection_name == "pgvector:chunk_embeddings"

    with pytest.raises(ValidationError):
        Settings(
            app_env="test",
            vector_store_provider="pgvector",
            database_url="sqlite:///./local.db",
        )

    with pytest.raises(ValidationError):
        Settings(
            app_env="production",
            vector_store_provider="pgvector",
            session_secret=SecretStr("a_very_strong_random_session_secret_value_123456"),
            proxy_shared_secret=SecretStr("a_very_strong_proxy_shared_secret_value_123"),
            database_url="postgresql+psycopg://u:p@db.example.com/app",
            readiness_check_db=False,
            allowed_origins="https://tutorgpt.example.com",
            session_cookie_secure=True,
        )
