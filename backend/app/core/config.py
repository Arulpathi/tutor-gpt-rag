"""Application settings and validation."""

import json
import secrets
from dataclasses import dataclass
from functools import lru_cache
from typing import Annotated, Literal

from pydantic import Field, SecretStr, field_validator, model_validator
from pydantic_settings import BaseSettings, NoDecode, SettingsConfigDict

_WEAK_SECRETS = {"", "changeme", "secret", "dev", "development", "test", "placeholder"}
_PROCESS_DEV_SECRET = secrets.token_urlsafe(32)


def normalize_database_url(url: str) -> str:
    """Normalize supported database URLs to SQLAlchemy's installed drivers."""
    value = url.strip()
    if value.startswith("postgres://"):
        return "postgresql+psycopg://" + value[len("postgres://") :]
    if value.startswith("postgresql://"):
        return "postgresql+psycopg://" + value[len("postgresql://") :]
    if value.startswith(("postgresql+psycopg://", "sqlite://")):
        return value
    raise ValueError(
        "DATABASE_URL must use sqlite://, postgres://, postgresql://, or postgresql+psycopg://"
    )


class Settings(BaseSettings):
    """Validated runtime settings loaded from environment variables."""

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    app_name: str = Field(default="TutorGPT", min_length=1, max_length=80)
    app_env: Literal["development", "test", "staging", "production"] = "development"
    app_version: str = Field(default="0.4.0", min_length=1, max_length=32)
    log_level: Literal["DEBUG", "INFO", "WARNING", "ERROR"] = "INFO"
    host: str = Field(default="0.0.0.0", min_length=1)
    port: int = Field(default=8000, ge=1, le=65535)

    allowed_origins: Annotated[list[str], NoDecode] = Field(
        default_factory=lambda: ["http://localhost:3000", "http://127.0.0.1:3000"]
    )

    # Security and upload guardrails
    session_secret: SecretStr | None = None
    session_cookie_name: str = Field(default="tutorgpt_session", min_length=1, max_length=64)
    session_csrf_cookie_name: str = Field(default="tutorgpt_csrf", min_length=1, max_length=64)
    session_cookie_secure: bool = False
    session_cookie_samesite: Literal["lax", "strict", "none"] = "lax"
    session_ttl_seconds: int = Field(default=86400, ge=60, le=2_592_000)

    session_create_rate_limit: int = Field(default=20, ge=1, le=1000)
    upload_rate_limit: int = Field(default=10, ge=1, le=500)
    rate_limit_window_seconds: int = Field(default=60, ge=1, le=3600)

    max_upload_bytes: int = Field(default=10 * 1024 * 1024, gt=0, le=50 * 1024 * 1024)
    max_multipart_overhead_bytes: int = Field(default=256 * 1024, gt=0, le=2 * 1024 * 1024)
    max_documents_per_session: int = Field(default=5, ge=1, le=50)
    max_failed_documents_per_session: int = Field(default=5, ge=1, le=50)
    max_session_storage_bytes: int = Field(default=25 * 1024 * 1024, gt=0, le=200 * 1024 * 1024)
    max_pdf_pages: int = Field(default=100, gt=0, le=500)
    max_image_pixels: int = Field(default=25_000_000, gt=0, le=100_000_000)
    max_extracted_chars_per_doc: int = Field(default=500_000, gt=0, le=5_000_000)
    max_chunks_per_doc: int = Field(default=600, gt=0, le=5_000)
    chunk_target_tokens: int = Field(default=384, ge=32, le=480)
    chunk_overlap_tokens: int = Field(default=64, ge=0, le=256)
    model_max_input_tokens: int = Field(default=512, ge=64, le=8192)
    parser_timeout_seconds: int = Field(default=30, gt=0, le=300)
    stale_processing_timeout_seconds: int = Field(default=120, ge=10, le=3600)
    session_cleanup_interval_seconds: int = Field(default=300, ge=10, le=86400)
    max_concurrent_ingestions: int = Field(default=2, ge=1, le=16)
    temp_upload_dir: str | None = None

    # Metadata persistence and readiness checks
    database_url: str = Field(default="sqlite:///./tutorgpt.db", min_length=1)
    db_connect_timeout_seconds: int = Field(default=3, ge=1, le=30)
    readiness_check_db: bool = False

    # Vector store configuration (qdrant for local/Compose, pgvector for cardless Neon production)
    vector_store_provider: Literal["qdrant", "pgvector"] = "qdrant"
    pgvector_timeout_seconds: float = Field(default=5.0, gt=0.1, le=60.0)
    qdrant_mode: Literal["remote", "memory"] = "remote"
    qdrant_url: str = Field(default="http://localhost:6333", min_length=1)
    qdrant_api_key: SecretStr | None = None
    qdrant_collection: str = Field(default="tutorgpt_chunks", min_length=1)
    qdrant_timeout_seconds: float = Field(default=5.0, gt=0.1, le=60.0)
    readiness_check_qdrant: bool = False

    @property
    def vector_collection_name(self) -> str:
        """Logical index namespace stored in cleanup outbox records."""
        if self.vector_store_provider == "pgvector":
            return "pgvector:chunk_embeddings"
        return self.qdrant_collection

    # Embedding & retrieval configuration (P1B; never downloaded or called on import)
    embedding_provider: Literal["fastembed", "fake"] = "fastembed"
    embedding_model: str = Field(default="BAAI/bge-small-en-v1.5", min_length=1)
    embedding_model_revision: str = Field(
        default="5c38ec7c405ec4b44b94cc5a9bb96e735b38267a", min_length=1
    )
    embedding_onnx_repo: str = Field(default="Qdrant/bge-small-en-v1.5-onnx-Q", min_length=1)
    embedding_onnx_revision: str = Field(
        default="aa8f8b060edb00e03bfdd08813a2949946c8ba55", min_length=1
    )
    embedding_dimensions: int = Field(default=384, ge=16, le=4096)
    embedding_batch_size: int = Field(default=16, ge=1, le=256)
    embedding_cache_dir: str | None = None
    embedding_query_prefix: str = "Represent this sentence for searching relevant passages: "
    max_concurrent_indexing: int = Field(default=2, ge=1, le=16)
    indexing_timeout_seconds: int = Field(default=60, ge=5, le=600)

    retrieval_candidate_k: int = Field(default=20, ge=1, le=100)
    retrieval_default_top_k: int = Field(default=5, ge=1, le=20)
    retrieval_max_top_k: int = Field(default=20, ge=1, le=50)
    retrieval_rrf_k: int = Field(default=60, ge=1, le=200)
    retrieval_max_query_chars: int = Field(default=1000, ge=10, le=5000)
    retrieval_timeout_seconds: float = Field(default=5.0, gt=0.1, le=60.0)
    bm25_max_cached_sessions: int = Field(default=100, ge=1, le=5000)
    bm25_max_chunks_per_session: int = Field(default=3000, ge=100, le=50000)

    # LLM & Grounded Generation configuration (P1C; lazy HTTP client, zero calls on import)
    llm_provider: Literal["groq", "fake"] = "groq"
    groq_api_key: SecretStr | None = None
    groq_base_url: str = Field(default="https://api.groq.com/openai/v1", min_length=1)
    groq_model: str = Field(default="openai/gpt-oss-20b", min_length=1)
    groq_temperature: float = Field(default=0.1, ge=0.0, le=1.0)
    groq_max_output_tokens: int = Field(default=1200, ge=64, le=4096)
    groq_timeout_seconds: float = Field(default=15.0, gt=0.5, le=120.0)
    groq_max_retries: int = Field(default=1, ge=0, le=3)
    llm_max_concurrent_requests: int = Field(default=4, ge=1, le=32)
    llm_session_chat_turn_limit: int = Field(default=20, ge=1, le=500)
    llm_server_outbound_limit: int = Field(default=120, ge=1, le=5000)
    llm_rate_limit_window_seconds: int = Field(default=3600, ge=1, le=86400)
    # Optional additional shared provider windows; enabled for free-tier production.
    llm_daily_outbound_limit: int | None = Field(default=None, ge=1, le=5000)
    llm_minute_outbound_limit: int | None = Field(default=None, ge=1, le=1000)

    # General chat has separate session and provider budgets. No paid fallback.
    general_chat_turn_limit: int = Field(default=30, ge=1, le=100)
    general_cloudflare_daily_limit: int = Field(default=120, ge=1, le=120)
    general_cloudflare_daily_millineurons: int = Field(default=7_500_000, ge=1, le=7_500_000)
    general_groq_fallback_enabled: bool = True
    general_groq_daily_limit: int = Field(default=10, ge=1, le=10)
    cloudflare_account_id: str | None = None
    cloudflare_api_token: SecretStr | None = None

    chat_history_max_messages: int = Field(default=6, ge=0, le=50)
    chat_evidence_max_tokens: int = Field(default=3000, ge=256, le=32000)
    chat_model_context_window: int = Field(default=32768, ge=2048, le=131072)
    chat_prompt_safety_margin_tokens: int = Field(default=512, ge=64, le=4096)
    max_conversations_per_session: int = Field(default=20, ge=1, le=200)
    max_messages_per_conversation: int = Field(default=100, ge=2, le=1000)
    max_chat_message_chars: int = Field(default=2000, ge=50, le=10000)

    demo_mode: bool = False
    proxy_shared_secret: SecretStr | None = None
    require_proxy_shared_secret: bool = False
    public_demo_only_mode: bool = False
    personal_workspace_enabled: bool | None = None
    personal_max_documents_per_session: int = Field(default=2, ge=1, le=20)
    personal_max_upload_bytes: int = Field(default=2 * 1024 * 1024, gt=0, le=20 * 1024 * 1024)
    personal_max_session_storage_bytes: int = Field(
        default=4 * 1024 * 1024, gt=0, le=50 * 1024 * 1024
    )
    personal_max_pdf_pages: int = Field(default=20, gt=0, le=200)
    personal_max_chunks_per_doc: int = Field(default=40, gt=0, le=500)
    personal_session_ttl_seconds: int = Field(default=7200, ge=60, le=86400)
    personal_chat_turn_limit: int = Field(default=5, ge=1, le=100)

    global_budget_window_seconds: int = Field(default=3600, ge=60, le=86400)
    global_max_personal_sessions_per_window: int = Field(default=20, ge=1, le=5000)
    global_max_ingestions_per_window: int = Field(default=30, ge=1, le=5000)
    public_demo_allowed_sha256s: Annotated[list[str], NoDecode] = Field(
        default_factory=lambda: [
            "58c0a3ffd83bda82da76431d639d26bd983f508e5be4a0deb459ae88df4a9175",
            "4f9b24807a1db7ab12e4ea48dd5e5f4445e0a81d51009c8a47882a2f5c44d3fb",
            "e1b6ab1e1f36af3e78cf49017111f8367df89db31e0fb17b42ad77266eb668d2",
            "3f37acdaef11cbfa1ff1c9f802342768b1915d5e0818bb6f74ba0218cb7630a6",
        ]
    )

    @property
    def allow_personal_workspaces(self) -> bool:
        """Whether users may open Study My Documents sessions with custom PDF uploads."""
        if self.public_demo_only_mode:
            return False
        if self.personal_workspace_enabled is not None:
            return self.personal_workspace_enabled
        return self.app_env in ("development", "test")

    @property
    def effective_session_secret(self) -> str:
        """Return configured secret or process-local dev secret when non-production."""
        if self.session_secret is not None:
            return self.session_secret.get_secret_value()
        return _PROCESS_DEV_SECRET

    @field_validator("allowed_origins", "public_demo_allowed_sha256s", mode="before")
    @classmethod
    def _parse_string_list(cls, value: object) -> list[str]:
        if isinstance(value, list):
            return [str(item).strip() for item in value if str(item).strip()]
        if isinstance(value, str):
            raw = value.strip()
            if not raw:
                return []
            if raw.startswith("["):
                parsed = json.loads(raw)
                if not isinstance(parsed, list):
                    raise ValueError("JSON list setting must decode to a list")
                return [str(item).strip() for item in parsed if str(item).strip()]
            return [item.strip() for item in raw.split(",") if item.strip()]
        raise ValueError("Setting must be a list or comma-separated string")

    @field_validator("database_url", mode="after")
    @classmethod
    def _validate_database_url(cls, value: str) -> str:
        return normalize_database_url(value)

    @model_validator(mode="after")
    def _validate_invariants(self) -> "Settings":
        if self.chunk_overlap_tokens >= self.chunk_target_tokens:
            raise ValueError("CHUNK_OVERLAP_TOKENS must be smaller than CHUNK_TARGET_TOKENS")
        if self.vector_store_provider == "pgvector" and self.database_url.startswith("sqlite://"):
            raise ValueError("VECTOR_STORE_PROVIDER=pgvector requires a PostgreSQL database_url")
        if self.app_env == "production":
            secret_value = (
                self.session_secret.get_secret_value().strip()
                if self.session_secret is not None
                else ""
            )
            if len(secret_value) < 32 or secret_value.lower() in _WEAK_SECRETS:
                raise ValueError(
                    "SESSION_SECRET must be at least 32 characters and non-default in production"
                )
            if not self.allowed_origins or "*" in self.allowed_origins:
                raise ValueError(
                    "ALLOWED_ORIGINS must list explicit origins without '*' in production"
                )
            if not self.session_cookie_secure:
                raise ValueError("SESSION_COOKIE_SECURE must be true in production")
            if self.database_url.startswith("sqlite://"):
                raise ValueError(
                    "SQLite database_url is disallowed in production; configure PostgreSQL"
                )
            if not self.readiness_check_db:
                raise ValueError("READINESS_CHECK_DB must be true in production")
            if self.vector_store_provider == "qdrant":
                if self.qdrant_mode != "remote" or not (
                    self.qdrant_api_key and self.qdrant_api_key.get_secret_value().strip()
                ):
                    raise ValueError(
                        "QDRANT_MODE=remote and non-empty QDRANT_API_KEY are required when "
                        "VECTOR_STORE_PROVIDER=qdrant in production"
                    )
                if not self.readiness_check_qdrant:
                    raise ValueError(
                        "READINESS_CHECK_QDRANT must be true when "
                        "VECTOR_STORE_PROVIDER=qdrant in production"
                    )
            prod_proxy_secret = (
                self.proxy_shared_secret.get_secret_value().strip()
                if self.proxy_shared_secret is not None
                else ""
            )
            if len(prod_proxy_secret) < 24 or prod_proxy_secret.lower() in _WEAK_SECRETS:
                raise ValueError(
                    "PROXY_SHARED_SECRET must be >= 24 non-default chars in production"
                )
        if self.require_proxy_shared_secret or self.proxy_shared_secret is not None:
            proxy_secret = (
                self.proxy_shared_secret.get_secret_value().strip()
                if self.proxy_shared_secret is not None
                else ""
            )
            if self.require_proxy_shared_secret and (
                len(proxy_secret) < 24 or proxy_secret.lower() in _WEAK_SECRETS
            ):
                raise ValueError(
                    "PROXY_SHARED_SECRET must be >= 24 non-default chars when required"
                )
        return self


@dataclass(frozen=True, slots=True)
class SessionEffectiveLimits:
    """Mode-aware effective session limits, strictly bounded by global server ceilings."""

    mode: Literal["demo", "personal"]
    max_documents: int
    max_upload_bytes: int
    max_storage_bytes: int
    max_pdf_pages: int
    max_chunks_per_doc: int
    ttl_seconds: int
    max_ai_questions: int


def resolve_session_limits(settings: Settings, mode: str) -> SessionEffectiveLimits:
    """Compute effective per-session limits preserving stricter global limits."""
    if mode == "personal":
        return SessionEffectiveLimits(
            mode="personal",
            max_documents=min(
                settings.personal_max_documents_per_session, settings.max_documents_per_session
            ),
            max_upload_bytes=min(settings.personal_max_upload_bytes, settings.max_upload_bytes),
            max_storage_bytes=min(
                settings.personal_max_session_storage_bytes, settings.max_session_storage_bytes
            ),
            max_pdf_pages=min(settings.personal_max_pdf_pages, settings.max_pdf_pages),
            max_chunks_per_doc=min(
                settings.personal_max_chunks_per_doc, settings.max_chunks_per_doc
            ),
            ttl_seconds=min(settings.personal_session_ttl_seconds, settings.session_ttl_seconds),
            max_ai_questions=min(
                settings.personal_chat_turn_limit, settings.llm_session_chat_turn_limit
            ),
        )
    return SessionEffectiveLimits(
        mode="demo",
        max_documents=settings.max_documents_per_session,
        max_upload_bytes=settings.max_upload_bytes,
        max_storage_bytes=settings.max_session_storage_bytes,
        max_pdf_pages=settings.max_pdf_pages,
        max_chunks_per_doc=settings.max_chunks_per_doc,
        ttl_seconds=settings.session_ttl_seconds,
        max_ai_questions=settings.llm_session_chat_turn_limit,
    )


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    """Return cached application settings instance."""
    return Settings()
