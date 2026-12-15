"""Retrieval request and evidence response schemas."""

from typing import Literal
from uuid import UUID

from pydantic import BaseModel, Field, field_validator


class RetrievalSearchRequest(BaseModel):
    """Validated retrieval search request."""

    query: str = Field(..., min_length=1, max_length=1000)
    document_ids: list[UUID] | None = Field(default=None, max_length=20)
    retrieval_mode: Literal["dense", "bm25", "hybrid"] = "hybrid"
    top_k: int = Field(default=5, ge=1, le=20)

    @field_validator("query")
    @classmethod
    def _strip_and_check_non_empty(cls, value: str) -> str:
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("Query must contain non-whitespace characters.")
        return cleaned


class RetrievedEvidenceItem(BaseModel):
    """Canonical PostgreSQL-revalidated retrieval evidence unit."""

    rank: int
    chunk_id: UUID
    chunk_uid: str
    document_id: UUID
    filename: str
    page_number: int
    chunk_index: int
    char_start: int
    char_end: int
    text: str
    dense_score: float | None = None
    dense_rank: int | None = None
    bm25_score: float | None = None
    bm25_rank: int | None = None
    rrf_score: float | None = None


class RetrievalSearchResponse(BaseModel):
    """Structured retrieval response with latency and ranked evidence."""

    retrieval_mode: Literal["dense", "bm25", "hybrid"]
    top_k: int
    retrieval_latency_ms: float
    results: list[RetrievedEvidenceItem]
