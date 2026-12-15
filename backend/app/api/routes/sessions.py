"""Anonymous session creation, inspection, and deletion routes."""

from fastapi import APIRouter, Depends, Request, Response, status
from sqlalchemy import func, select
from sqlalchemy.orm import Session, sessionmaker

from backend.app.core.config import Settings
from backend.app.core.errors import RateLimitError
from backend.app.core.rate_limit import SlidingWindowRateLimiter
from backend.app.core.security import (
    clear_session_cookies,
    create_new_session,
    get_client_identifier,
    get_current_session,
    purge_expired_sessions,
    set_session_cookies,
    verify_request_origin,
)
from backend.app.rag.bm25 import SessionBM25Cache
from backend.app.schemas.sessions import SessionDeleteResponse, SessionResponse
from backend.app.storage.database import get_db
from backend.app.storage.models import DocumentRecord, SessionRecord
from backend.app.storage.outbox import enqueue_vector_cleanup, process_vector_cleanup_outbox
from backend.app.storage.vector_store import QdrantVectorStore

router = APIRouter(prefix="/api/v1/sessions", tags=["sessions"])


def _build_session_response(
    db: Session,
    session: SessionRecord,
    settings: Settings,
) -> SessionResponse:
    stats = db.execute(
        select(
            func.count(DocumentRecord.id),
            func.coalesce(func.sum(DocumentRecord.file_size_bytes), 0),
        ).where(
            DocumentRecord.session_id == session.id,
            DocumentRecord.status != "failed",
        )
    ).one()
    return SessionResponse(
        session_id=session.id,
        expires_at=session.expires_at,
        csrf_token=session.csrf_token,
        document_count=int(stats[0] or 0),
        storage_used_bytes=int(stats[1] or 0),
        max_documents=settings.max_documents_per_session,
        max_storage_bytes=settings.max_session_storage_bytes,
        max_upload_bytes=settings.max_upload_bytes,
        public_demo_only=settings.public_demo_only_mode,
    )


@router.post("", response_model=SessionResponse, status_code=status.HTTP_201_CREATED)
def create_session(
    request: Request,
    response: Response,
    db: Session = Depends(get_db),
) -> SessionResponse:
    """Issue a new anonymous server-backed session credential via HttpOnly cookie."""
    settings: Settings = request.app.state.settings
    verify_request_origin(request, settings)
    limiter: SlidingWindowRateLimiter = request.app.state.rate_limiter
    client_id = get_client_identifier(request)
    allowed, retry_after = limiter.check_and_record(
        f"session_create:{client_id}",
        limit=settings.session_create_rate_limit,
        window_seconds=settings.rate_limit_window_seconds,
    )
    if not allowed:
        raise RateLimitError(
            "Session creation rate limit exceeded.",
            retry_after_seconds=retry_after,
        )

    bm25_cache: SessionBM25Cache = request.app.state.bm25_cache
    purged = purge_expired_sessions(
        db,
        collection_name=settings.qdrant_collection,
        bm25_cache=bm25_cache,
    )
    session, raw_token = create_new_session(db, settings)
    if purged > 0:
        session_factory: sessionmaker[Session] = request.app.state.db_session_factory
        vector_store: QdrantVectorStore = request.app.state.vector_store
        process_vector_cleanup_outbox(session_factory, vector_store)

    set_session_cookies(
        response,
        raw_token=raw_token,
        csrf_token=session.csrf_token,
        settings=settings,
    )
    return _build_session_response(db, session, settings)


@router.get("/current", response_model=SessionResponse, status_code=status.HTTP_200_OK)
def get_current_session_info(
    request: Request,
    session: SessionRecord = Depends(get_current_session),
    db: Session = Depends(get_db),
) -> SessionResponse:
    """Return metadata and storage quota counters for the authenticated session."""
    settings: Settings = request.app.state.settings
    return _build_session_response(db, session, settings)


@router.delete("/current", response_model=SessionDeleteResponse, status_code=status.HTTP_200_OK)
def delete_current_session(
    request: Request,
    response: Response,
    session: SessionRecord = Depends(get_current_session),
    db: Session = Depends(get_db),
) -> SessionDeleteResponse:
    """Delete the authenticated session, cascading to documents, chunks, and Qdrant vectors."""
    settings: Settings = request.app.state.settings
    session_id = session.id
    enqueue_vector_cleanup(
        db,
        session_id=session_id,
        document_id=None,
        collection_name=settings.qdrant_collection,
        reason="session_delete",
    )
    db.delete(session)
    db.commit()

    bm25_cache: SessionBM25Cache = request.app.state.bm25_cache
    bm25_cache.invalidate_session(session_id)

    session_factory: sessionmaker[Session] = request.app.state.db_session_factory
    vector_store: QdrantVectorStore = request.app.state.vector_store
    process_vector_cleanup_outbox(session_factory, vector_store)

    clear_session_cookies(response, settings)
    return SessionDeleteResponse(status="deleted", session_id=session_id)
