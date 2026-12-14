"""Application settings and validation."""

import json
from functools import lru_cache
from typing import Annotated, Literal

from pydantic import Field, SecretStr, field_validator, model_validator
from pydantic_settings import BaseSettings, NoDecode, SettingsConfigDict

_WEAK_SECRETS = {"", "changeme", "secret", "dev", "development", "test", "placeholder"}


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
    app_version: str = Field(default="0.1.0", min_length=1, max_length=32)
    log_level: Literal["DEBUG", "INFO", "WARNING", "ERROR"] = "INFO"
    host: str = Field(default="0.0.0.0", min_length=1)
    port: int = Field(default=8000, ge=1, le=65535)

    allowed_origins: Annotated[list[str], NoDecode] = Field(
        default_factory=lambda: ["http://localhost:3000", "http://127.0.0.1:3000"]
    )

    # Security and planned upload guardrails
    session_secret: SecretStr | None = None
    session_ttl_seconds: int = Field(default=86400, ge=60, le=2_592_000)
    max_upload_bytes: int = Field(default=10 * 1024 * 1024, gt=0, le=50 * 1024 * 1024)
    max_pdf_pages: int = Field(default=100, gt=0, le=500)
    max_image_pixels: int = Field(default=25_000_000, gt=0, le=100_000_000)
    parser_timeout_seconds: int = Field(default=30, gt=0, le=300)
    max_concurrent_ingestions: int = Field(default=2, ge=1, le=16)

    # Metadata persistence and readiness checks
    database_url: str = Field(default="sqlite:///./tutorgpt.db", min_length=1)
    db_connect_timeout_seconds: int = Field(default=3, ge=1, le=30)
    readiness_check_db: bool = False

    # Vector store configuration (used in P1; never initialized on import)
    qdrant_url: str = Field(default="http://localhost:6333", min_length=1)
    qdrant_api_key: SecretStr | None = None
    qdrant_collection: str = Field(default="tutorgpt_chunks", min_length=1)
    qdrant_timeout_seconds: float = Field(default=2.0, gt=0.1, le=30.0)
    readiness_check_qdrant: bool = False

    # Embedding & LLM configuration (used in P1; never downloaded or called on import)
    embedding_model: str = Field(default="BAAI/bge-small-en-v1.5", min_length=1)
    llm_provider: Literal["groq"] = "groq"
    groq_api_key: SecretStr | None = None
    groq_model: str = Field(default="llama-3.1-8b-instant", min_length=1)

    demo_mode: bool = False

    @field_validator("allowed_origins", mode="before")
    @classmethod
    def _parse_allowed_origins(cls, value: object) -> list[str]:
        if isinstance(value, list):
            return [str(item).strip() for item in value if str(item).strip()]
        if isinstance(value, str):
            raw = value.strip()
            if not raw:
                return []
            if raw.startswith("["):
                parsed = json.loads(raw)
                if not isinstance(parsed, list):
                    raise ValueError("ALLOWED_ORIGINS JSON value must be a list")
                return [str(item).strip() for item in parsed if str(item).strip()]
            return [origin.strip() for origin in raw.split(",") if origin.strip()]
        raise ValueError("ALLOWED_ORIGINS must be a list or comma-separated string")

    @field_validator("database_url", mode="after")
    @classmethod
    def _validate_database_url(cls, value: str) -> str:
        return normalize_database_url(value)

    @model_validator(mode="after")
    def _validate_production_invariants(self) -> "Settings":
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
            if "*" in self.allowed_origins:
                raise ValueError("Wildcard '*' in ALLOWED_ORIGINS is disallowed in production")
        return self


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    """Return cached application settings instance."""
    return Settings()
