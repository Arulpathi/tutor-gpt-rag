"""Secure digital PDF upload, inspection, chunk listing, and deletion routes."""

import asyncio
import logging
import tempfile
from pathlib import Path
from uuid import UUID

from fastapi import APIRouter, Depends, File, Query, Request, UploadFile, status
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from backend.app.core.config import Settings
from backend.app.core.errors import (
    AppError,
    ConflictError,
    NotFoundError,
    PayloadTooLargeError,
    RateLimitError,
    ServiceBusyError,
    UnprocessableEntityError,
)
from backend.app.core.rate_limit import SlidingWindowRateLimiter
from backend.app.core.security import get_client_identifier, get_current_session
from backend.app.ingestion.chunker import chunk_pages
from backend.app.ingestion.validation import sanitize_display_filename, stream_upload_to_temp
from backend.app.schemas.documents import (
    DocumentChunkListResponse,
    DocumentChunkResponse,
    DocumentDeleteResponse,
    DocumentListResponse,
    DocumentResponse,
)
from backend.app.storage.database import get_db
from backend.app.storage.models import DocumentChunkRecord, DocumentRecord, SessionRecord, utc_now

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
        status=doc.status,  # type: ignore[arg-type]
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


@router.post("", response_model=DocumentResponse, status_code=status.HTTP_201_CREATED)
async def upload_document(
    request: Request,
    file: UploadFile = File(...),
    session: SessionRecord = Depends(get_current_session),
    db: Session = Depends(get_db),
) -> DocumentResponse:
    """Validate, parse, chunk, and persist an uploaded digital PDF for the active session."""
    settings: Settings = request.app.state.settings
    limiter: SlidingWindowRateLimiter = request.app.state.rate_limiter
    client_id = get_client_identifier(request)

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
    doc: DocumentRecord | None = None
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
            max_bytes=settings.max_upload_bytes,
        )

        existing = db.scalar(
            select(DocumentRecord).where(
                DocumentRecord.session_id == session.id,
                DocumentRecord.content_sha256 == content_sha256,
            )
        )
        if existing is not None:
            if existing.status != "failed":
                raise ConflictError(
                    "A document with identical content already exists in this session.",
                    error_code="DUPLICATE_DOCUMENT",
                )
            db.delete(existing)
            db.commit()

        quota_row = db.execute(
            select(
                func.count(DocumentRecord.id),
                func.coalesce(func.sum(DocumentRecord.file_size_bytes), 0),
            ).where(
                DocumentRecord.session_id == session.id,
                DocumentRecord.status != "failed",
            )
        ).one()
        doc_count = int(quota_row[0] or 0)
        storage_used = int(quota_row[1] or 0)

        if doc_count >= settings.max_documents_per_session:
            raise UnprocessableEntityError(
                f"Session document limit ({settings.max_documents_per_session}) reached.",
                error_code="DOCUMENT_QUOTA_EXCEEDED",
            )
        if storage_used + file_size > settings.max_session_storage_bytes:
            raise PayloadTooLargeError(
                "Session storage quota exceeded.",
                error_code="SESSION_STORAGE_QUOTA_EXCEEDED",
            )

        now = utc_now()
        doc = DocumentRecord(
            session_id=session.id,
            filename=display_name,
            content_type="application/pdf",
            content_sha256=content_sha256,
            file_size_bytes=file_size,
            status="uploaded",
            created_at=now,
            updated_at=now,
        )
        db.add(doc)
        db.commit()
        db.refresh(doc)

        doc.status = "parsing"
        doc.updated_at = utc_now()
        db.commit()

        parser_fn = request.app.state.pdf_parser
        parsed = await parser_fn(
            temp_path,
            max_pages=settings.max_pdf_pages,
            max_extracted_chars=settings.max_extracted_chars_per_doc,
            timeout_seconds=settings.parser_timeout_seconds,
        )
        chunks = chunk_pages(
            parsed.pages,
            document_id=doc.id,
            target_tokens=settings.chunk_target_tokens,
            overlap_tokens=settings.chunk_overlap_tokens,
            max_chunks=settings.max_chunks_per_doc,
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
        doc.error_code = None
        doc.error_message = None
        doc.updated_at = utc_now()
        db.commit()
        db.refresh(doc)
        return _to_document_response(doc)
    except AppError as exc:
        if doc is not None:
            db.rollback()
            doc.status = "failed"
            doc.error_code = exc.error_code[:64]
            doc.error_message = exc.message[:500]
            doc.updated_at = utc_now()
            db.commit()
        raise
    except Exception as exc:
        logger.error("Unexpected document ingestion failure type=%s", type(exc).__name__)
        if doc is not None:
            db.rollback()
            doc.status = "failed"
            doc.error_code = "INGESTION_FAILED"
            doc.error_message = "Document processing failed."
            doc.updated_at = utc_now()
            db.commit()
        raise AppError("Failed to process uploaded document.") from exc
    finally:
        await file.close()
        if temp_path is not None:
            temp_path.unlink(missing_ok=True)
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
    session: SessionRecord = Depends(get_current_session),
    db: Session = Depends(get_db),
) -> DocumentDeleteResponse:
    """Delete an owned document and cascade-delete all persisted chunks."""
    doc = _get_owned_document(db, document_id=document_id, session_id=session.id)
    doc_id = doc.id
    db.delete(doc)
    db.commit()
    return DocumentDeleteResponse(status="deleted", document_id=doc_id)
