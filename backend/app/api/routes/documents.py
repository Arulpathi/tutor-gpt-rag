"""Secure digital PDF upload, indexing, chunk inspection, and deletion routes."""

import asyncio
import logging
import tempfile
import threading
from functools import partial
from pathlib import Path
from uuid import UUID

import anyio
from fastapi import APIRouter, Depends, File, Query, Request, UploadFile, status
from sqlalchemy import delete, func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, sessionmaker

from backend.app.core.config import Settings, resolve_session_limits
from backend.app.core.errors import (
    AppError,
    ConflictError,
    ForbiddenError,
    GatewayTimeoutError,
    NotFoundError,
    PayloadTooLargeError,
    RateLimitError,
    ServiceBusyError,
    UnauthorizedError,
    UnprocessableEntityError,
)
from backend.app.core.rate_limit import SlidingWindowRateLimiter
from backend.app.core.security import ensure_utc, get_client_identifier, get_current_session
from backend.app.ingestion.chunker import DocumentChunkData, chunk_pages
from backend.app.ingestion.pdf_parser import ParsedPdfResult
from backend.app.ingestion.validation import sanitize_display_filename, stream_upload_to_temp
from backend.app.providers.embeddings import EmbeddingProvider
from backend.app.rag.bm25 import SessionBM25Cache
from backend.app.rag.chat_service import scrub_deleted_document_from_conversations
from backend.app.schemas.documents import (
    DocumentChunkListResponse,
    DocumentChunkResponse,
    DocumentDeleteResponse,
    DocumentListResponse,
    DocumentResponse,
)
from backend.app.storage.budgets import consume_persistent_global_budget_in_tx
from backend.app.storage.database import get_db
from backend.app.storage.models import DocumentChunkRecord, DocumentRecord, SessionRecord, utc_now
from backend.app.storage.outbox import enqueue_vector_cleanup, process_vector_cleanup_outbox
from backend.app.storage.vector_store import VectorChunkPoint, VectorStore

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/api/v1/documents", tags=["documents"])


def _to_document_response(doc: DocumentRecord) -> DocumentResponse:
    return DocumentResponse(
        id=doc.id,
        filename=doc.filename,
        content_type=doc.content_type,
        content_sha256=doc.content_sha256,
        file_size_bytes=doc.file_size_bytes,
        page_count=doc.page_count,
        extracted_char_count=doc.extracted_char_count,
        chunk_count=doc.chunk_count,
        indexed_chunk_count=doc.indexed_chunk_count,
        embedding_model=doc.embedding_model,
        embedding_version=doc.embedding_version,
        indexed_at=doc.indexed_at,
        status=doc.status,  # type: ignore[arg-type]
        failure_stage=doc.failure_stage,  # type: ignore[arg-type]
        error_code=doc.error_code,
        error_message=doc.error_message,
        created_at=doc.created_at,
        updated_at=doc.updated_at,
    )


def _get_owned_document(
    db: Session,
    *,
    document_id: UUID,
    session_id: UUID,
) -> DocumentRecord:
    doc = db.scalar(
        select(DocumentRecord).where(
            DocumentRecord.id == document_id,
            DocumentRecord.session_id == session_id,
        )
    )
    if doc is None:
        raise NotFoundError("Document not found.", error_code="DOCUMENT_NOT_FOUND")
    return doc


def _prune_excess_failed_documents(
    db: Session,
    *,
    session_id: UUID,
    max_failed_records: int,
    collection_name: str,
) -> None:
    failed_rows = db.execute(
        select(DocumentRecord.id, DocumentRecord.failure_stage)
        .where(
            DocumentRecord.session_id == session_id,
            DocumentRecord.status == "failed",
        )
        .order_by(DocumentRecord.updated_at.asc(), DocumentRecord.created_at.asc())
    ).all()
    excess = len(failed_rows) - (max_failed_records - 1)
    if excess > 0:
        to_prune = failed_rows[:excess]
        for doc_id, failure_stage in to_prune:
            if failure_stage == "indexing":
                enqueue_vector_cleanup(
                    db,
                    session_id=session_id,
                    document_id=doc_id,
                    collection_name=collection_name,
                    reason="failed_indexing",
                )
        db.execute(delete(DocumentRecord).where(DocumentRecord.id.in_([r[0] for r in to_prune])))


def _reserve_document_slot(
    session_factory: sessionmaker[Session],
    *,
    session_id: UUID,
    display_name: str,
    content_sha256: str,
    file_size: int,
    settings: Settings,
) -> UUID:
    """Atomically lock session row, prune failed docs, enforce quotas, and create record."""
    with session_factory() as db:
        session_row = db.scalar(
            select(SessionRecord).where(SessionRecord.id == session_id).with_for_update()
        )
        now = utc_now()
        if session_row is None or ensure_utc(session_row.expires_at) <= now:
            raise UnauthorizedError("Session is invalid or expired.")

        existing = db.scalar(
            select(DocumentRecord).where(
                DocumentRecord.session_id == session_id,
                DocumentRecord.content_sha256 == content_sha256,
            )
        )
        if existing is not None:
            if existing.status != "failed":
                raise ConflictError(
                    "A document with identical content already exists in this session.",
                    error_code="DUPLICATE_DOCUMENT",
                )
            if existing.failure_stage == "indexing":
                enqueue_vector_cleanup(
                    db,
                    session_id=session_id,
                    document_id=existing.id,
                    collection_name=settings.vector_collection_name,
                    reason="failed_indexing",
                )
            db.delete(existing)
            db.flush()

        _prune_excess_failed_documents(
            db,
            session_id=session_id,
            max_failed_records=settings.max_failed_documents_per_session,
            collection_name=settings.vector_collection_name,
        )

        quota_row = db.execute(
            select(
                func.count(DocumentRecord.id),
                func.coalesce(func.sum(DocumentRecord.file_size_bytes), 0),
            ).where(
                DocumentRecord.session_id == session_id,
                DocumentRecord.status != "failed",
            )
        ).one()
        doc_count = int(quota_row[0] or 0)
        storage_used = int(quota_row[1] or 0)
        effective_limits = resolve_session_limits(settings, session_row.mode)

        if session_row.mode == "personal" and not settings.allow_personal_workspaces:
            raise ForbiddenError(
                "Personal PDF workspaces are currently disabled on this deployment.",
                error_code="PERSONAL_WORKSPACE_DISABLED",
            )
        if doc_count >= effective_limits.max_documents:
            raise UnprocessableEntityError(
                f"Session document limit ({effective_limits.max_documents}) reached.",
                error_code="DOCUMENT_QUOTA_EXCEEDED",
            )
        if storage_used + file_size > effective_limits.max_storage_bytes:
            raise PayloadTooLargeError(
                "Session storage quota exceeded.",
                error_code="SESSION_STORAGE_QUOTA_EXCEEDED",
            )

        consume_persistent_global_budget_in_tx(
            db,
            budget_key="global:ingestions",
            limit=settings.global_max_ingestions_per_window,
            window_seconds=settings.global_budget_window_seconds,
            error_message="Global PDF processing capacity reached for this period.",
        )

        doc = DocumentRecord(
            session_id=session_id,
            filename=display_name,
            content_type="application/pdf",
            content_sha256=content_sha256,
            file_size_bytes=file_size,
            status="uploaded",
            created_at=now,
            updated_at=now,
        )
        db.add(doc)
        try:
            db.flush()
        except IntegrityError as exc:
            db.rollback()
            raise ConflictError(
                "A document with identical content already exists in this session.",
                error_code="DUPLICATE_DOCUMENT",
            ) from exc

        doc.status = "parsing"
        doc.updated_at = utc_now()
        db.commit()
        return doc.id


def _finalize_document_parsed(
    session_factory: sessionmaker[Session],
    *,
    document_id: UUID,
    session_id: UUID,
    parsed: ParsedPdfResult,
    chunks: list[DocumentChunkData],
) -> DocumentResponse:
    """Persist chunks and mark document parsed if session/document are still active."""
    with session_factory() as db:
        session_row = db.scalar(
            select(SessionRecord).where(SessionRecord.id == session_id).with_for_update()
        )
        now = utc_now()
        if session_row is None or ensure_utc(session_row.expires_at) <= now:
            raise UnauthorizedError("Session expired before document ingestion completed.")

        doc = db.scalar(
            select(DocumentRecord).where(
                DocumentRecord.id == document_id,
                DocumentRecord.session_id == session_id,
            )
        )
        if doc is None:
            raise NotFoundError(
                "Document was deleted before processing completed.",
                error_code="DOCUMENT_NOT_FOUND",
            )

        chunk_records = [
            DocumentChunkRecord(
                document_id=doc.id,
                page_number=chunk.page_number,
                chunk_index=chunk.chunk_index,
                chunk_uid=chunk.chunk_uid,
                text=chunk.text,
                token_count=chunk.token_count,
                char_start=chunk.char_start,
                char_end=chunk.char_end,
            )
            for chunk in chunks
        ]
        db.add_all(chunk_records)
        doc.page_count = parsed.page_count
        doc.extracted_char_count = parsed.extracted_char_count
        doc.chunk_count = len(chunk_records)
        doc.status = "parsed"
        doc.failure_stage = None
        doc.error_code = None
        doc.error_message = None
        doc.updated_at = utc_now()
        db.commit()
        db.refresh(doc)
        return _to_document_response(doc)


def _mark_document_failed(
    session_factory: sessionmaker[Session],
    *,
    document_id: UUID,
    session_id: UUID,
    failure_stage: str,
    error_code: str,
    error_message: str,
    collection_name: str | None = None,
    expected_generation: int | None = None,
) -> None:
    """Persist failure metadata if generation still matches and enqueue generation cleanup."""
    with session_factory() as db:
        doc = db.scalar(
            select(DocumentRecord)
            .where(
                DocumentRecord.id == document_id,
                DocumentRecord.session_id == session_id,
            )
            .with_for_update()
        )
        if doc is None:
            return
        if expected_generation is not None and (
            doc.status != "indexing" or doc.indexing_generation != expected_generation
        ):
            # A newer attempt or deletion has already superseded this worker; only fence cleanup.
            if failure_stage == "indexing" and collection_name:
                enqueue_vector_cleanup(
                    db,
                    session_id=session_id,
                    document_id=document_id,
                    indexing_generation=expected_generation,
                    collection_name=collection_name,
                    reason="failed_indexing",
                )
                db.commit()
            return
        doc.status = "failed"
        doc.failure_stage = failure_stage
        doc.error_code = error_code[:64]
        doc.error_message = error_message[:500]
        doc.indexed_chunk_count = 0
        doc.indexed_at = None
        doc.updated_at = utc_now()
        if failure_stage == "indexing" and collection_name:
            enqueue_vector_cleanup(
                db,
                session_id=session_id,
                document_id=document_id,
                indexing_generation=expected_generation,
                collection_name=collection_name,
                reason="failed_indexing",
            )
        db.commit()


def _reserve_indexing_slot(
    session_factory: sessionmaker[Session],
    *,
    document_id: UUID,
    session_id: UUID,
    embedding_model: str,
    embedding_version: str,
    settings: Settings,
) -> tuple[bool, DocumentResponse | None, list[DocumentChunkRecord], int]:
    """Lock session/doc rows, increment generation, and transition -> indexing."""
    with session_factory() as db:
        session_row = db.scalar(
            select(SessionRecord).where(SessionRecord.id == session_id).with_for_update()
        )
        now = utc_now()
        if session_row is None or ensure_utc(session_row.expires_at) <= now:
            raise UnauthorizedError("Session is invalid or expired.")

        doc = db.scalar(
            select(DocumentRecord)
            .where(
                DocumentRecord.id == document_id,
                DocumentRecord.session_id == session_id,
            )
            .with_for_update()
        )
        if doc is None:
            raise NotFoundError("Document not found.", error_code="DOCUMENT_NOT_FOUND")

        if doc.status == "indexing":
            raise ConflictError(
                "Document indexing is already in progress.",
                error_code="INDEXING_IN_PROGRESS",
            )

        if (
            doc.status == "ready"
            and doc.embedding_model == embedding_model
            and doc.embedding_version == embedding_version
            and doc.indexed_chunk_count == doc.chunk_count
        ):
            return True, _to_document_response(doc), [], doc.indexing_generation

        allowed_to_index = doc.status in ("parsed", "ready") or (
            doc.status == "failed" and doc.failure_stage == "indexing"
        )
        if not allowed_to_index:
            raise ConflictError(
                "Document must finish digital PDF parsing before indexing.",
                error_code="DOCUMENT_NOT_PARSED",
            )

        chunks = list(
            db.scalars(
                select(DocumentChunkRecord)
                .where(DocumentChunkRecord.document_id == doc.id)
                .order_by(DocumentChunkRecord.chunk_index.asc())
            )
        )
        if not chunks:
            raise UnprocessableEntityError(
                "Document contains zero chunks to index.",
                error_code="EMPTY_DOCUMENT",
            )

        if session_row.mode == "personal" and not settings.allow_personal_workspaces:
            raise ForbiddenError(
                "Personal PDF workspaces are currently disabled on this deployment.",
                error_code="PERSONAL_WORKSPACE_DISABLED",
            )
        # Every real indexing attempt, including failed retries, consumes a
        # separate persistent budget; idempotent ready responses do not.
        consume_persistent_global_budget_in_tx(
            db,
            budget_key="global:indexing",
            limit=settings.global_max_ingestions_per_window,
            window_seconds=settings.global_budget_window_seconds,
            error_message="Global PDF indexing capacity reached for this period.",
        )
        doc.indexing_generation += 1
        generation = doc.indexing_generation
        doc.status = "indexing"
        doc.failure_stage = None
        doc.error_code = None
        doc.error_message = None
        doc.indexed_chunk_count = 0
        doc.updated_at = utc_now()
        db.commit()
        return False, None, chunks, generation


def _is_generation_active(
    session_factory: sessionmaker[Session],
    *,
    session_id: UUID,
    document_id: UUID,
    expected_generation: int,
    cancel_event: threading.Event,
) -> bool:
    if cancel_event.is_set():
        return False
    with session_factory() as db:
        session_row = db.scalar(select(SessionRecord).where(SessionRecord.id == session_id))
        if session_row is None or ensure_utc(session_row.expires_at) <= utc_now():
            return False
        doc = db.scalar(
            select(DocumentRecord).where(
                DocumentRecord.id == document_id,
                DocumentRecord.session_id == session_id,
            )
        )
        return (
            doc is not None
            and doc.status == "indexing"
            and doc.indexing_generation == expected_generation
        )


def _embed_and_upsert_sync(
    chunks: list[DocumentChunkRecord],
    *,
    session_id: UUID,
    document_id: UUID,
    indexing_generation: int,
    session_factory: sessionmaker[Session],
    cancel_event: threading.Event,
    embedding_provider: EmbeddingProvider,
    vector_store: VectorStore,
    batch_size: int,
) -> int:
    def _cancelled() -> bool:
        return not _is_generation_active(
            session_factory,
            session_id=session_id,
            document_id=document_id,
            expected_generation=indexing_generation,
            cancel_event=cancel_event,
        )

    if _cancelled():
        return 0
    texts = [chunk.text for chunk in chunks]
    vectors = embedding_provider.embed_passages(texts)
    if _cancelled():
        return 0
    points = [
        VectorChunkPoint(
            chunk_id=chunk.id,
            document_id=document_id,
            session_id=session_id,
            page_number=chunk.page_number,
            chunk_index=chunk.chunk_index,
            vector=vec,
            indexing_generation=indexing_generation,
        )
        for chunk, vec in zip(chunks, vectors, strict=True)
    ]
    return vector_store.upsert_document_chunks(
        points,
        embedding_model=embedding_provider.model_name,
        embedding_version=embedding_provider.model_version,
        batch_size=batch_size,
        cancel_check=_cancelled,
    )


def _finalize_document_ready(
    session_factory: sessionmaker[Session],
    *,
    document_id: UUID,
    session_id: UUID,
    expected_generation: int,
    indexed_count: int,
    expected_count: int,
    embedding_model: str,
    embedding_version: str,
    collection_name: str,
    bm25_cache: SessionBM25Cache,
) -> DocumentResponse:
    """Mark ready only if session, document, and generation remain active after upsert."""
    with session_factory() as db:
        session_row = db.scalar(
            select(SessionRecord).where(SessionRecord.id == session_id).with_for_update()
        )
        now = utc_now()
        if session_row is None or ensure_utc(session_row.expires_at) <= now:
            enqueue_vector_cleanup(
                db,
                session_id=session_id,
                document_id=document_id,
                indexing_generation=expected_generation,
                collection_name=collection_name,
                reason="session_expired",
            )
            db.commit()
            bm25_cache.invalidate_session(session_id)
            raise UnauthorizedError("Session expired before indexing completed.")

        doc = db.scalar(
            select(DocumentRecord)
            .where(
                DocumentRecord.id == document_id,
                DocumentRecord.session_id == session_id,
            )
            .with_for_update()
        )
        if (
            doc is None
            or doc.status != "indexing"
            or doc.indexing_generation != expected_generation
        ):
            enqueue_vector_cleanup(
                db,
                session_id=session_id,
                document_id=document_id,
                indexing_generation=expected_generation,
                collection_name=collection_name,
                reason="stale_indexing_generation",
            )
            db.commit()
            bm25_cache.invalidate_session(session_id)
            raise NotFoundError(
                "Document was deleted or modified before indexing completed.",
                error_code="DOCUMENT_NOT_FOUND",
            )

        if indexed_count != expected_count:
            enqueue_vector_cleanup(
                db,
                session_id=session_id,
                document_id=document_id,
                indexing_generation=expected_generation,
                collection_name=collection_name,
                reason="failed_indexing",
            )
            doc.status = "failed"
            doc.failure_stage = "indexing"
            doc.error_code = "PARTIAL_VECTOR_UPSERT"
            doc.error_message = "Not all document chunks were indexed."
            doc.updated_at = utc_now()
            db.commit()
            raise AppError(
                "Document indexing failed due to partial vector upsert.",
                error_code="INDEXING_FAILED",
            )

        previous_generation = expected_generation - 1
        if previous_generation >= 1:
            enqueue_vector_cleanup(
                db,
                session_id=session_id,
                document_id=document_id,
                indexing_generation=previous_generation,
                collection_name=collection_name,
                reason="superseded_generation",
            )

        doc.status = "ready"
        doc.failure_stage = None
        doc.error_code = None
        doc.error_message = None
        doc.embedding_model = embedding_model
        doc.embedding_version = embedding_version
        doc.indexed_chunk_count = indexed_count
        doc.indexed_at = now
        doc.updated_at = now
        db.commit()
        db.refresh(doc)
        bm25_cache.invalidate_session(session_id)
        return _to_document_response(doc)


@router.post("", response_model=DocumentResponse, status_code=status.HTTP_201_CREATED)
async def upload_document(
    request: Request,
    file: UploadFile = File(...),
    session: SessionRecord = Depends(get_current_session),
    db: Session = Depends(get_db),
) -> DocumentResponse:
    """Validate, parse, chunk, and persist an uploaded digital PDF for the active session."""
    del db
    settings: Settings = request.app.state.settings
    session_factory: sessionmaker[Session] = request.app.state.db_session_factory
    limiter: SlidingWindowRateLimiter = request.app.state.rate_limiter
    client_id = get_client_identifier(request)

    if session.mode == "personal" and not settings.allow_personal_workspaces:
        raise ForbiddenError(
            "Personal PDF workspaces are currently disabled on this deployment.",
            error_code="PERSONAL_WORKSPACE_DISABLED",
        )

    allowed, retry_after = limiter.check_and_record(
        f"upload:{session.id}:{client_id}",
        limit=settings.upload_rate_limit,
        window_seconds=settings.rate_limit_window_seconds,
    )
    if not allowed:
        raise RateLimitError(
            "Document upload rate limit exceeded.",
            retry_after_seconds=retry_after,
        )

    semaphore: asyncio.Semaphore = request.app.state.ingestion_semaphore
    try:
        await asyncio.wait_for(semaphore.acquire(), timeout=0.05)
    except TimeoutError as exc:
        raise ServiceBusyError() from exc

    temp_path: Path | None = None
    doc_id: UUID | None = None
    effective_limits = resolve_session_limits(settings, session.mode)
    try:
        display_name = sanitize_display_filename(file.filename)
        upload_dir = (
            Path(settings.temp_upload_dir)
            if settings.temp_upload_dir
            else Path(tempfile.gettempdir()) / "tutorgpt_uploads"
        )
        temp_path, file_size, content_sha256 = await stream_upload_to_temp(
            file,
            temp_dir=upload_dir,
            max_bytes=effective_limits.max_upload_bytes,
        )

        if settings.public_demo_only_mode or session.mode == "demo":
            if content_sha256 not in set(settings.public_demo_allowed_sha256s):
                raise ForbiddenError(
                    "Demo sessions permit only curated synthetic sample documents. "
                    "Reset your session and start Study My Documents to upload personal PDFs.",
                    error_code="PUBLIC_SYNTHETIC_DEMO_ONLY",
                )

        doc_id = await anyio.to_thread.run_sync(
            partial(
                _reserve_document_slot,
                session_factory,
                session_id=session.id,
                display_name=display_name,
                content_sha256=content_sha256,
                file_size=file_size,
                settings=settings,
            )
        )

        parser_fn = request.app.state.pdf_parser
        parsed = await parser_fn(
            temp_path,
            max_pages=effective_limits.max_pdf_pages,
            max_extracted_chars=settings.max_extracted_chars_per_doc,
            timeout_seconds=settings.parser_timeout_seconds,
        )
        chunks = await anyio.to_thread.run_sync(
            partial(
                chunk_pages,
                parsed.pages,
                document_id=doc_id,
                target_tokens=settings.chunk_target_tokens,
                overlap_tokens=settings.chunk_overlap_tokens,
                max_model_tokens=settings.model_max_input_tokens,
                max_chunks=effective_limits.max_chunks_per_doc,
            )
        )

        return await anyio.to_thread.run_sync(
            partial(
                _finalize_document_parsed,
                session_factory,
                document_id=doc_id,
                session_id=session.id,
                parsed=parsed,
                chunks=chunks,
            )
        )
    except AppError as exc:
        if doc_id is not None:
            await anyio.to_thread.run_sync(
                partial(
                    _mark_document_failed,
                    session_factory,
                    document_id=doc_id,
                    session_id=session.id,
                    failure_stage="parsing",
                    error_code=exc.error_code,
                    error_message=exc.message,
                )
            )
        raise
    except asyncio.CancelledError:
        if doc_id is not None:
            try:
                await asyncio.shield(
                    anyio.to_thread.run_sync(
                        partial(
                            _mark_document_failed,
                            session_factory,
                            document_id=doc_id,
                            session_id=session.id,
                            failure_stage="parsing",
                            error_code="INGESTION_CANCELLED",
                            error_message="Document ingestion was cancelled.",
                        )
                    )
                )
            except Exception:
                pass
        raise
    except Exception as exc:
        logger.error("Unexpected document ingestion failure type=%s", type(exc).__name__)
        if doc_id is not None:
            await anyio.to_thread.run_sync(
                partial(
                    _mark_document_failed,
                    session_factory,
                    document_id=doc_id,
                    session_id=session.id,
                    failure_stage="parsing",
                    error_code="INGESTION_FAILED",
                    error_message="Document processing failed.",
                )
            )
        raise AppError("Failed to process uploaded document.") from exc
    finally:
        try:
            await file.close()
        except Exception:
            logger.warning("Failed to close uploaded file handle cleanly")
        try:
            if temp_path is not None:
                temp_path.unlink(missing_ok=True)
        except Exception:
            logger.warning("Failed to remove temporary upload file")
        finally:
            semaphore.release()


@router.post(
    "/{document_id}/index",
    response_model=DocumentResponse,
    status_code=status.HTTP_200_OK,
)
async def index_document(
    document_id: UUID,
    request: Request,
    session: SessionRecord = Depends(get_current_session),
    db: Session = Depends(get_db),
) -> DocumentResponse:
    """Embed and index an owned parsed document into Qdrant idempotently."""
    del db
    settings: Settings = request.app.state.settings
    session_factory: sessionmaker[Session] = request.app.state.db_session_factory
    embedding_provider: EmbeddingProvider = request.app.state.embedding_provider
    vector_store: VectorStore = request.app.state.vector_store
    bm25_cache: SessionBM25Cache = request.app.state.bm25_cache
    semaphore: asyncio.Semaphore = request.app.state.indexing_semaphore

    try:
        await asyncio.wait_for(semaphore.acquire(), timeout=0.05)
    except TimeoutError as exc:
        raise ServiceBusyError(
            "Indexing capacity is currently busy. Please retry shortly."
        ) from exc

    reserved_indexing = False
    indexing_generation: int | None = None
    cancel_event = threading.Event()
    try:
        already_ready, ready_resp, chunks, indexing_generation = await anyio.to_thread.run_sync(
            partial(
                _reserve_indexing_slot,
                session_factory,
                document_id=document_id,
                session_id=session.id,
                embedding_model=embedding_provider.model_name,
                embedding_version=embedding_provider.model_version,
                settings=settings,
            )
        )
        if already_ready and ready_resp is not None:
            return ready_resp

        reserved_indexing = True
        try:
            indexed_count = await asyncio.wait_for(
                anyio.to_thread.run_sync(
                    partial(
                        _embed_and_upsert_sync,
                        chunks,
                        session_id=session.id,
                        document_id=document_id,
                        indexing_generation=indexing_generation,
                        session_factory=session_factory,
                        cancel_event=cancel_event,
                        embedding_provider=embedding_provider,
                        vector_store=vector_store,
                        batch_size=settings.embedding_batch_size,
                    )
                ),
                timeout=settings.indexing_timeout_seconds,
            )
        except TimeoutError as exc:
            cancel_event.set()
            raise GatewayTimeoutError(
                "Document indexing exceeded the allowed processing timeout.",
                error_code="INDEXING_TIMEOUT",
            ) from exc

        result = await anyio.to_thread.run_sync(
            partial(
                _finalize_document_ready,
                session_factory,
                document_id=document_id,
                session_id=session.id,
                expected_generation=indexing_generation,
                indexed_count=indexed_count,
                expected_count=len(chunks),
                embedding_model=embedding_provider.model_name,
                embedding_version=embedding_provider.model_version,
                collection_name=settings.vector_collection_name,
                bm25_cache=bm25_cache,
            )
        )
        await anyio.to_thread.run_sync(
            partial(process_vector_cleanup_outbox, session_factory, vector_store)
        )
        return result
    except AppError as exc:
        cancel_event.set()
        if reserved_indexing and exc.error_code not in ("DOCUMENT_NOT_FOUND", "UNAUTHORIZED"):
            await anyio.to_thread.run_sync(
                partial(
                    _mark_document_failed,
                    session_factory,
                    document_id=document_id,
                    session_id=session.id,
                    failure_stage="indexing",
                    error_code=exc.error_code,
                    error_message=exc.message,
                    collection_name=settings.vector_collection_name,
                    expected_generation=indexing_generation,
                )
            )
            await anyio.to_thread.run_sync(
                partial(process_vector_cleanup_outbox, session_factory, vector_store)
            )
        raise
    except asyncio.CancelledError:
        cancel_event.set()
        if reserved_indexing:
            try:
                await asyncio.shield(
                    anyio.to_thread.run_sync(
                        partial(
                            _mark_document_failed,
                            session_factory,
                            document_id=document_id,
                            session_id=session.id,
                            failure_stage="indexing",
                            error_code="INDEXING_CANCELLED",
                            error_message="Document indexing was cancelled.",
                            collection_name=settings.vector_collection_name,
                            expected_generation=indexing_generation,
                        )
                    )
                )
            except Exception:
                pass
        raise
    except Exception as exc:
        cancel_event.set()
        logger.error("Unexpected document indexing failure type=%s", type(exc).__name__)
        if reserved_indexing:
            await anyio.to_thread.run_sync(
                partial(
                    _mark_document_failed,
                    session_factory,
                    document_id=document_id,
                    session_id=session.id,
                    failure_stage="indexing",
                    error_code="INDEXING_FAILED",
                    error_message="Document indexing failed.",
                    collection_name=settings.vector_collection_name,
                    expected_generation=indexing_generation,
                )
            )
            await anyio.to_thread.run_sync(
                partial(process_vector_cleanup_outbox, session_factory, vector_store)
            )
        raise AppError("Failed to index document.") from exc
    finally:
        cancel_event.set()
        if reserved_indexing:
            try:
                await anyio.to_thread.run_sync(
                    partial(process_vector_cleanup_outbox, session_factory, vector_store)
                )
            except Exception:
                pass
        semaphore.release()


@router.get("", response_model=DocumentListResponse, status_code=status.HTTP_200_OK)
def list_documents(
    session: SessionRecord = Depends(get_current_session),
    db: Session = Depends(get_db),
) -> DocumentListResponse:
    """List documents belonging to the authenticated session."""
    docs = list(
        db.scalars(
            select(DocumentRecord)
            .where(DocumentRecord.session_id == session.id)
            .order_by(DocumentRecord.created_at.desc())
        )
    )
    return DocumentListResponse(
        items=[_to_document_response(doc) for doc in docs],
        total=len(docs),
    )


@router.get("/{document_id}", response_model=DocumentResponse, status_code=status.HTTP_200_OK)
def get_document(
    document_id: UUID,
    session: SessionRecord = Depends(get_current_session),
    db: Session = Depends(get_db),
) -> DocumentResponse:
    """Fetch a single document owned by the authenticated session."""
    doc = _get_owned_document(db, document_id=document_id, session_id=session.id)
    return _to_document_response(doc)


@router.get(
    "/{document_id}/chunks",
    response_model=DocumentChunkListResponse,
    status_code=status.HTTP_200_OK,
)
def get_document_chunks(
    document_id: UUID,
    page_number: int | None = Query(default=None, ge=1),
    limit: int = Query(default=100, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
    session: SessionRecord = Depends(get_current_session),
    db: Session = Depends(get_db),
) -> DocumentChunkListResponse:
    """List persisted page-aware chunks for an owned document."""
    doc = _get_owned_document(db, document_id=document_id, session_id=session.id)

    filters = [DocumentChunkRecord.document_id == doc.id]
    if page_number is not None:
        filters.append(DocumentChunkRecord.page_number == page_number)

    total = int(db.scalar(select(func.count(DocumentChunkRecord.id)).where(*filters)) or 0)
    rows = list(
        db.scalars(
            select(DocumentChunkRecord)
            .where(*filters)
            .order_by(DocumentChunkRecord.chunk_index.asc())
            .offset(offset)
            .limit(limit)
        )
    )
    return DocumentChunkListResponse(
        document_id=doc.id,
        filename=doc.filename,
        items=[
            DocumentChunkResponse(
                id=row.id,
                document_id=row.document_id,
                page_number=row.page_number,
                chunk_index=row.chunk_index,
                chunk_uid=row.chunk_uid,
                text=row.text,
                token_count=row.token_count,
                char_start=row.char_start,
                char_end=row.char_end,
            )
            for row in rows
        ],
        total=total,
        limit=limit,
        offset=offset,
    )


@router.delete(
    "/{document_id}",
    response_model=DocumentDeleteResponse,
    status_code=status.HTTP_200_OK,
)
def delete_document(
    document_id: UUID,
    request: Request,
    session: SessionRecord = Depends(get_current_session),
    db: Session = Depends(get_db),
) -> DocumentDeleteResponse:
    """Delete an owned document, cascade chunks, and enqueue Qdrant vector cleanup."""
    settings: Settings = request.app.state.settings
    doc = _get_owned_document(db, document_id=document_id, session_id=session.id)
    doc_id = doc.id
    enqueue_vector_cleanup(
        db,
        session_id=session.id,
        document_id=doc_id,
        collection_name=settings.vector_collection_name,
        reason="document_delete",
    )
    scrub_deleted_document_from_conversations(
        db,
        session_id=session.id,
        document_id=doc_id,
        updated_at=utc_now(),
    )
    db.delete(doc)
    db.commit()

    bm25_cache: SessionBM25Cache = request.app.state.bm25_cache
    bm25_cache.invalidate_session(session.id)

    session_factory: sessionmaker[Session] = request.app.state.db_session_factory
    vector_store: VectorStore = request.app.state.vector_store
    process_vector_cleanup_outbox(session_factory, vector_store)
    return DocumentDeleteResponse(status="deleted", document_id=doc_id)
