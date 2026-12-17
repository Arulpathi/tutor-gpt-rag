"""SQLAlchemy ORM models for sessions, documents, chunks, and vector cleanup outbox."""

from datetime import UTC, datetime
from uuid import UUID, uuid4

from pgvector.sqlalchemy import Vector
from sqlalchemy import (
    Boolean,
    CheckConstraint,
    DateTime,
    Float,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
    Uuid,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from backend.app.storage.database import Base


def utc_now() -> datetime:
    """Return current timezone-aware UTC timestamp."""
    return datetime.now(UTC)


class SessionRecord(Base):
    """Anonymous server-issued session storing only hashed credentials."""

    __tablename__ = "sessions"
    __table_args__ = (
        CheckConstraint("mode IN ('demo', 'personal')", name="ck_sessions_valid_mode"),
        CheckConstraint("ai_questions_used >= 0", name="ck_sessions_ai_questions_non_negative"),
        CheckConstraint(
            "general_ai_questions_used >= 0", name="ck_sessions_general_ai_non_negative"
        ),
    )

    id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid4)
    token_hash: Mapped[str] = mapped_column(String(64), nullable=False, unique=True, index=True)
    csrf_token: Mapped[str] = mapped_column(String(64), nullable=False)
    mode: Mapped[str] = mapped_column(String(20), nullable=False, default="demo")
    ai_questions_used: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    general_ai_questions_used: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utc_now
    )
    expires_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, index=True
    )
    last_seen_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utc_now
    )

    documents: Mapped[list["DocumentRecord"]] = relationship(
        back_populates="session",
        cascade="all, delete-orphan",
        passive_deletes=True,
    )
    conversations: Mapped[list["ConversationRecord"]] = relationship(
        back_populates="session",
        cascade="all, delete-orphan",
        passive_deletes=True,
    )


class DocumentRecord(Base):
    """Uploaded document metadata and explicit P1A/P1B ingestion & indexing lifecycle."""

    __tablename__ = "documents"
    __table_args__ = (
        UniqueConstraint(
            "session_id", "content_sha256", name="uq_documents_session_content_sha256"
        ),
        CheckConstraint("file_size_bytes > 0", name="ck_documents_file_size_positive"),
        CheckConstraint(
            "page_count IS NULL OR page_count >= 0", name="ck_documents_page_count_non_negative"
        ),
        CheckConstraint(
            "extracted_char_count >= 0", name="ck_documents_extracted_char_count_non_negative"
        ),
        CheckConstraint("chunk_count >= 0", name="ck_documents_chunk_count_non_negative"),
        CheckConstraint(
            "indexed_chunk_count >= 0", name="ck_documents_indexed_chunk_count_non_negative"
        ),
        CheckConstraint(
            "indexing_generation >= 0", name="ck_documents_indexing_generation_non_negative"
        ),
        CheckConstraint(
            "status IN ('uploaded', 'parsing', 'parsed', 'indexing', 'ready', 'failed')",
            name="ck_documents_valid_status",
        ),
        CheckConstraint(
            "failure_stage IS NULL OR failure_stage IN ('parsing', 'indexing')",
            name="ck_documents_valid_failure_stage",
        ),
    )

    id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid4)
    session_id: Mapped[UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("sessions.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    filename: Mapped[str] = mapped_column(String(255), nullable=False)
    content_type: Mapped[str] = mapped_column(String(100), nullable=False)
    content_sha256: Mapped[str] = mapped_column(String(64), nullable=False)
    file_size_bytes: Mapped[int] = mapped_column(Integer, nullable=False)
    page_count: Mapped[int | None] = mapped_column(Integer, nullable=True)
    extracted_char_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    chunk_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    indexed_chunk_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    indexing_generation: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    embedding_model: Mapped[str | None] = mapped_column(String(120), nullable=True)
    embedding_version: Mapped[str | None] = mapped_column(String(120), nullable=True)
    indexed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    status: Mapped[str] = mapped_column(String(20), nullable=False, default="uploaded")
    failure_stage: Mapped[str | None] = mapped_column(String(20), nullable=True)
    error_code: Mapped[str | None] = mapped_column(String(64), nullable=True)
    error_message: Mapped[str | None] = mapped_column(String(500), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utc_now
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utc_now, onupdate=utc_now
    )

    session: Mapped[SessionRecord] = relationship(back_populates="documents")
    chunks: Mapped[list["DocumentChunkRecord"]] = relationship(
        back_populates="document",
        cascade="all, delete-orphan",
        passive_deletes=True,
        order_by="DocumentChunkRecord.chunk_index",
    )


class DocumentChunkRecord(Base):
    """Deterministic page-aware token chunk linked strictly to its parent document."""

    __tablename__ = "document_chunks"
    __table_args__ = (
        UniqueConstraint("document_id", "chunk_index", name="uq_chunks_document_chunk_index"),
        Index("ix_chunks_document_page", "document_id", "page_number"),
        CheckConstraint("page_number >= 1", name="ck_chunks_page_number_one_based"),
        CheckConstraint("chunk_index >= 0", name="ck_chunks_chunk_index_non_negative"),
        CheckConstraint("token_count > 0", name="ck_chunks_token_count_positive"),
        CheckConstraint("char_start >= 0", name="ck_chunks_char_start_non_negative"),
        CheckConstraint("char_end > char_start", name="ck_chunks_char_end_gt_start"),
    )

    id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid4)
    document_id: Mapped[UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("documents.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    page_number: Mapped[int] = mapped_column(Integer, nullable=False)
    chunk_index: Mapped[int] = mapped_column(Integer, nullable=False)
    chunk_uid: Mapped[str] = mapped_column(String(64), nullable=False)
    text: Mapped[str] = mapped_column(Text, nullable=False)
    token_count: Mapped[int] = mapped_column(Integer, nullable=False)
    char_start: Mapped[int] = mapped_column(Integer, nullable=False)
    char_end: Mapped[int] = mapped_column(Integer, nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utc_now
    )

    document: Mapped[DocumentRecord] = relationship(back_populates="chunks")


class VectorCleanupOutbox(Base):
    """Durable cleanup queue ensuring Qdrant deletes eventually converge after PG commits."""

    __tablename__ = "vector_cleanup_outbox"
    __table_args__ = (
        CheckConstraint("attempts >= 0", name="ck_outbox_attempts_non_negative"),
        CheckConstraint(
            "indexing_generation IS NULL OR indexing_generation >= 0",
            name="ck_outbox_indexing_generation_non_negative",
        ),
    )

    id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid4)
    session_id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), nullable=False, index=True)
    document_id: Mapped[UUID | None] = mapped_column(Uuid(as_uuid=True), nullable=True, index=True)
    indexing_generation: Mapped[int | None] = mapped_column(Integer, nullable=True)
    collection_name: Mapped[str] = mapped_column(String(128), nullable=False)
    reason: Mapped[str] = mapped_column(String(64), nullable=False)
    attempts: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    last_error: Mapped[str | None] = mapped_column(String(300), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utc_now
    )
    next_retry_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utc_now, index=True
    )


class ConversationRecord(Base):
    """Session-owned multi-turn grounded Q&A conversation."""

    __tablename__ = "conversations"
    __table_args__ = (
        CheckConstraint("message_count >= 0", name="ck_conversations_message_count_non_negative"),
        CheckConstraint("chat_mode IN ('documents', 'general')", name="ck_conversations_chat_mode"),
    )

    id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid4)
    session_id: Mapped[UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("sessions.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    title: Mapped[str] = mapped_column(String(160), nullable=False, default="New Conversation")
    chat_mode: Mapped[str] = mapped_column(String(16), nullable=False, default="documents")
    selected_document_ids_json: Mapped[str] = mapped_column(Text, nullable=False, default="[]")
    message_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utc_now
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utc_now, onupdate=utc_now
    )

    session: Mapped[SessionRecord] = relationship(back_populates="conversations")
    messages: Mapped[list["ConversationMessageRecord"]] = relationship(
        back_populates="conversation",
        cascade="all, delete-orphan",
        passive_deletes=True,
        order_by="ConversationMessageRecord.sequence_number",
    )


class ConversationMessageRecord(Base):
    """Ordered user or assistant turn storing verified citations and provider telemetry."""

    __tablename__ = "conversation_messages"
    __table_args__ = (
        UniqueConstraint(
            "conversation_id",
            "sequence_number",
            name="uq_messages_conversation_sequence",
        ),
        CheckConstraint("sequence_number >= 1", name="ck_messages_sequence_positive"),
        CheckConstraint("role IN ('user', 'assistant')", name="ck_messages_valid_role"),
        CheckConstraint(
            "answer_status IN ("
            "'user_prompt', 'answered', 'insufficient_evidence', "
            "'retrieval_only_fallback', 'provider_error'"
            ")",
            name="ck_messages_valid_answer_status",
        ),
        CheckConstraint(
            "outbound_attempts >= 0", name="ck_messages_outbound_attempts_non_negative"
        ),
    )

    id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid4)
    conversation_id: Mapped[UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("conversations.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    sequence_number: Mapped[int] = mapped_column(Integer, nullable=False)
    role: Mapped[str] = mapped_column(String(16), nullable=False)
    content: Mapped[str] = mapped_column(Text, nullable=False)
    selected_document_ids_json: Mapped[str] = mapped_column(Text, nullable=False, default="[]")
    answer_status: Mapped[str] = mapped_column(String(32), nullable=False)
    citations_json: Mapped[str] = mapped_column(Text, nullable=False, default="[]")
    retrieval_mode: Mapped[str | None] = mapped_column(String(16), nullable=True)
    provider: Mapped[str | None] = mapped_column(String(32), nullable=True)
    model: Mapped[str | None] = mapped_column(String(120), nullable=True)
    outbound_attempts: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    prompt_tokens: Mapped[int | None] = mapped_column(Integer, nullable=True)
    completion_tokens: Mapped[int | None] = mapped_column(Integer, nullable=True)
    total_tokens: Mapped[int | None] = mapped_column(Integer, nullable=True)
    retrieval_latency_ms: Mapped[float | None] = mapped_column(Float, nullable=True)
    generation_latency_ms: Mapped[float | None] = mapped_column(Float, nullable=True)
    external_processing_consented: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False
    )
    error_code: Mapped[str | None] = mapped_column(String(64), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utc_now
    )

    conversation: Mapped[ConversationRecord] = relationship(back_populates="messages")


class ChunkEmbeddingRecord(Base):
    """Generation-fenced pgvector embedding record without raw document text duplication."""

    __tablename__ = "chunk_embeddings"
    __table_args__ = (
        CheckConstraint("indexing_generation >= 1", name="ck_chunk_embeddings_gen_positive"),
        CheckConstraint("page_number >= 1", name="ck_chunk_embeddings_page_positive"),
        CheckConstraint("chunk_index >= 0", name="ck_chunk_embeddings_index_non_negative"),
        Index(
            "ix_chunk_embeddings_scope",
            "session_id",
            "document_id",
            "embedding_model",
            "embedding_version",
            "indexing_generation",
        ),
        Index(
            "ix_chunk_embeddings_document_gen",
            "document_id",
            "indexing_generation",
        ),
    )

    chunk_id: Mapped[UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("document_chunks.id", ondelete="CASCADE"),
        primary_key=True,
    )
    indexing_generation: Mapped[int] = mapped_column(Integer, primary_key=True)
    document_id: Mapped[UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("documents.id", ondelete="CASCADE"),
        nullable=False,
    )
    session_id: Mapped[UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("sessions.id", ondelete="CASCADE"),
        nullable=False,
    )
    page_number: Mapped[int] = mapped_column(Integer, nullable=False)
    chunk_index: Mapped[int] = mapped_column(Integer, nullable=False)
    embedding_model: Mapped[str] = mapped_column(String(120), nullable=False)
    embedding_version: Mapped[str] = mapped_column(String(120), nullable=False)
    embedding: Mapped[list[float]] = mapped_column(
        Vector(384).with_variant(Text(), "sqlite"),
        nullable=False,
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utc_now
    )


class GlobalBudgetWindowRecord(Base):
    """Restart-resistant persistent sliding/fixed global resource budget counters."""

    __tablename__ = "global_budget_windows"
    __table_args__ = (
        CheckConstraint("window_seconds > 0", name="ck_global_budget_window_positive"),
        CheckConstraint("used_count >= 0", name="ck_global_budget_used_non_negative"),
    )

    budget_key: Mapped[str] = mapped_column(String(64), primary_key=True)
    window_started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    window_seconds: Mapped[int] = mapped_column(Integer, nullable=False)
    used_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utc_now, onupdate=utc_now
    )
