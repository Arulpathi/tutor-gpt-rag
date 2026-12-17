"""Pydantic schemas for conversations, multi-turn messages, verified citations, and chat."""

from datetime import datetime
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, Field, field_validator


class ConversationCreateRequest(BaseModel):
    """Request to create a session-scoped grounded Q&A conversation."""

    title: str = Field(default="New Conversation", min_length=1, max_length=160)
    chat_mode: Literal["documents", "general"] = "documents"
    document_ids: list[UUID] = Field(default_factory=list, max_length=20)

    @field_validator("title")
    @classmethod
    def _clean_title(cls, value: str) -> str:
        cleaned = " ".join(value.split())
        if not cleaned:
            raise ValueError("Conversation title must contain non-whitespace characters.")
        return cleaned


class VerifiedCitation(BaseModel):
    """Canonical PostgreSQL-verified source citation attached to an assistant answer."""

    evidence_id: str
    chunk_id: UUID
    chunk_uid: str
    document_id: UUID
    filename: str
    page_number: int
    chunk_index: int
    char_start: int
    char_end: int
    excerpt: str
    source_deleted: bool = False


class ConversationMessageResponse(BaseModel):
    """Single persisted conversation message with verified citations and telemetry."""

    id: UUID
    conversation_id: UUID
    sequence_number: int
    role: Literal["user", "assistant"]
    content: str
    selected_document_ids: list[UUID]
    answer_status: Literal[
        "user_prompt",
        "answered",
        "insufficient_evidence",
        "retrieval_only_fallback",
        "provider_error",
    ]
    citations: list[VerifiedCitation]
    retrieval_mode: str | None = None
    provider: str | None = None
    model: str | None = None
    outbound_attempts: int = 0
    prompt_tokens: int | None = None
    completion_tokens: int | None = None
    total_tokens: int | None = None
    retrieval_latency_ms: float | None = None
    generation_latency_ms: float | None = None
    error_code: str | None = None
    created_at: datetime


class ConversationSummaryResponse(BaseModel):
    """Conversation metadata without message payload."""

    id: UUID
    title: str
    chat_mode: Literal["documents", "general"] = "documents"
    selected_document_ids: list[UUID]
    message_count: int
    created_at: datetime
    updated_at: datetime


class ConversationListResponse(BaseModel):
    """Paginated list of conversations owned by the active session."""

    items: list[ConversationSummaryResponse]
    total: int
    limit: int
    offset: int


class ConversationDetailResponse(BaseModel):
    """Conversation metadata paired with paginated chronological messages."""

    conversation: ConversationSummaryResponse
    messages: list[ConversationMessageResponse]
    total_messages: int
    limit: int
    offset: int


class ConversationDeleteResponse(BaseModel):
    """Confirmation payload after deleting a conversation."""

    status: Literal["deleted"]
    conversation_id: UUID


class ChatRequest(BaseModel):
    """Authenticated multi-turn grounded Q&A request."""

    conversation_id: UUID | None = None
    chat_mode: Literal["documents", "general"] = "documents"
    general_processing_consented: bool = False
    allow_general_fallback: bool = False
    answer_language: Literal["auto", "en", "ta", "hi"] = "auto"
    query: str = Field(..., min_length=1, max_length=2000)
    document_ids: list[UUID] | None = Field(default=None, max_length=20)
    retrieval_mode: Literal["dense", "bm25", "hybrid"] = "hybrid"
    top_k: int = Field(default=5, ge=1, le=20)
    external_processing_consented: bool = False
    allow_retrieval_fallback: bool = True

    @field_validator("query")
    @classmethod
    def _clean_query(cls, value: str) -> str:
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("Query must contain non-whitespace characters.")
        return cleaned


class EvidenceQuoteRef(BaseModel):
    """Explicit 1-to-1 binding between a cited evidence ID and its verified quote."""

    evidence_id: str
    quote: str


class ChatAnswerSegment(BaseModel):
    """Individual answer claim linked to explicit evidence-to-quote pairs."""

    claim: str
    citations: list[EvidenceQuoteRef]


class ChatResponse(BaseModel):
    """Complete verified grounded chat turn response."""

    conversation_id: UUID
    user_message_id: UUID
    message_id: UUID
    answer_status: Literal[
        "answered",
        "insufficient_evidence",
        "retrieval_only_fallback",
        "provider_error",
    ]
    answer_text: str
    segments: list[ChatAnswerSegment]
    citations: list[VerifiedCitation]
    retrieval_mode: Literal["dense", "bm25", "hybrid", "general"]
    retrieval_latency_ms: float
    generation_latency_ms: float | None = None
    provider: str
    model: str
    outbound_attempts: int
    provider_invocations: int = 0
    external_http_attempts: int = 0
    fake_invocations: int = 0
    retry_attempts: int = 0
    repair_attempts: int = 0
    prompt_tokens: int | None = None
    completion_tokens: int | None = None
    total_tokens: int | None = None
    fallback_used: bool = False
    error_code: str | None = None
