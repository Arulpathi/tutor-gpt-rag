"""Pydantic schemas for document ingestion, indexing lifecycle, and page-aware chunks."""

from datetime import datetime
from typing import Literal
from uuid import UUID

from pydantic import BaseModel


class DocumentResponse(BaseModel):
    """Document metadata and lifecycle state."""

    id: UUID
    filename: str
    content_type: str
    content_sha256: str
    file_size_bytes: int
    page_count: int | None
    extracted_char_count: int
    chunk_count: int
    indexed_chunk_count: int = 0
    embedding_model: str | None = None
    embedding_version: str | None = None
    indexed_at: datetime | None = None
    status: Literal["uploaded", "parsing", "parsed", "indexing", "ready", "failed"]
    failure_stage: Literal["parsing", "indexing"] | None = None
    error_code: str | None = None
    error_message: str | None = None
    created_at: datetime
    updated_at: datetime


class DocumentListResponse(BaseModel):
    """List of documents belonging to the authenticated session."""

    items: list[DocumentResponse]
    total: int


class DocumentChunkResponse(BaseModel):
    """Persisted page-aware chunk metadata and text."""

    id: UUID
    document_id: UUID
    page_number: int
    chunk_index: int
    chunk_uid: str
    text: str
    token_count: int
    char_start: int
    char_end: int


class DocumentChunkListResponse(BaseModel):
    """Paginated list of chunks for an owned document."""

    document_id: UUID
    filename: str
    items: list[DocumentChunkResponse]
    total: int
    limit: int
    offset: int


class DocumentDeleteResponse(BaseModel):
    """Confirmation payload after deleting a document."""

    status: Literal["deleted"]
    document_id: UUID
