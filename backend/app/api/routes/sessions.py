"""Anonymous session creation, inspection, and deletion routes."""

from fastapi import APIRouter, Body, Depends, Request, Response, status
from sqlalchemy import func, select
from sqlalchemy.orm import Session, sessionmaker

from backend.app.core.config import Settings, resolve_session_limits
from backend.app.core.errors import ForbiddenError, RateLimitError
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
from backend.app.schemas.sessions import (
    SessionCreateRequest,
    SessionDeleteResponse,
    SessionResponse,
    WorkspaceCapabilitiesResponse,
    WorkspaceLimitsSummary,
)
from backend.app.storage.budgets import consume_persistent_global_budget
from backend.app.storage.database import get_db
from backend.app.storage.models import DocumentRecord, SessionRecord
from backend.app.storage.outbox import enqueue_vector_cleanup, process_vector_cleanup_outbox
from backend.app.storage.vector_store import VectorStore

router = APIRouter(prefix="/api/v1/sessions", tags=["sessions"])


def _to_limits_summary(settings: Settings, mode: str) -> WorkspaceLimitsSummary:
    limits = resolve_session_limits(settings, mode)
    return WorkspaceLimitsSummary(
        max_documents=limits.max_documents,
        max_upload_bytes=limits.max_upload_bytes,
        max_storage_bytes=limits.max_storage_bytes,
        max_pdf_pages=limits.max_pdf_pages,
        max_chunks_per_doc=limits.max_chunks_per_doc,
        ttl_seconds=limits.ttl_seconds,
        max_ai_questions=limits.max_ai_questions,
    )


def _build_session_response(
    db: Session,
    session: SessionRecord,
    settings: Settings,
) -> SessionResponse:
    limits = resolve_session_limits(settings, session.mode)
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
        mode=limits.mode,
        expires_at=session.expires_at,
        csrf_token=session.csrf_token,
        document_count=int(stats[0] or 0),
        storage_used_bytes=int(stats[1] or 0),
        max_documents=limits.max_documents,
        max_storage_bytes=limits.max_storage_bytes,
        max_upload_bytes=limits.max_upload_bytes,
        max_pdf_pages=limits.max_pdf_pages,
        max_chunks_per_doc=limits.max_chunks_per_doc,
        general_ai_questions_used=session.general_ai_questions_used,
        max_general_ai_questions=settings.general_chat_turn_limit,
        ai_questions_used=session.ai_questions_used,
        max_ai_questions=limits.max_ai_questions,
        public_demo_only=(not settings.allow_personal_workspaces) or limits.mode == "demo",
        personal_workspace_enabled=settings.allow_personal_workspaces,
    )


@router.get(
    "/capabilities",
    response_model=WorkspaceCapabilitiesResponse,
    status_code=status.HTTP_200_OK,
)
def get_workspace_capabilities(request: Request) -> WorkspaceCapabilitiesResponse:
    """Expose deployment workspace mode availability and server-enforced limits."""
    settings: Settings = request.app.state.settings
    return WorkspaceCapabilitiesResponse(
        personal_workspace_enabled=settings.allow_personal_workspaces,
        public_demo_only=settings.public_demo_only_mode,
        demo_limits=_to_limits_summary(settings, "demo"),
        personal_limits=_to_limits_summary(settings, "personal"),
    )


@router.post("", response_model=SessionResponse, status_code=status.HTTP_201_CREATED)
def create_session(
    request: Request,
    response: Response,
    payload: SessionCreateRequest | None = Body(default=None),
    db: Session = Depends(get_db),
) -> SessionResponse:
    """Issue a new anonymous server-backed session credential via HttpOnly cookie."""
    settings: Settings = request.app.state.settings
    verify_request_origin(request, settings)
    requested_mode = payload.mode if payload is not None else None
    target_mode = (
        requested_mode
        if requested_mode is not None
        else ("personal" if settings.allow_personal_workspaces else "demo")
    )
    if target_mode == "personal" and not settings.allow_personal_workspaces:
        raise ForbiddenError(
            "Personal PDF workspaces are currently disabled on this deployment.",
            error_code="PERSONAL_WORKSPACE_DISABLED",
        )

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

    session_factory: sessionmaker[Session] = request.app.state.db_session_factory
    if target_mode == "personal":
        consume_persistent_global_budget(
            session_factory,
            budget_key="global:personal_sessions",
            limit=settings.global_max_personal_sessions_per_window,
            window_seconds=settings.global_budget_window_seconds,
            error_message="Global personal workspace creation limit reached for this period.",
        )

    bm25_cache: SessionBM25Cache = request.app.state.bm25_cache
    purged = purge_expired_sessions(
        db,
        collection_name=settings.vector_collection_name,
        bm25_cache=bm25_cache,
    )
    session, raw_token = create_new_session(db, settings, mode=target_mode)
    if purged > 0:
        vector_store: VectorStore = request.app.state.vector_store
        process_vector_cleanup_outbox(session_factory, vector_store)

    limits = resolve_session_limits(settings, target_mode)
    set_session_cookies(
        response,
        raw_token=raw_token,
        csrf_token=session.csrf_token,
        settings=settings,
        max_age_seconds=limits.ttl_seconds,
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
        collection_name=settings.vector_collection_name,
        reason="session_delete",
    )
    db.delete(session)
    db.commit()

    bm25_cache: SessionBM25Cache = request.app.state.bm25_cache
    bm25_cache.invalidate_session(session_id)

    session_factory: sessionmaker[Session] = request.app.state.db_session_factory
    vector_store: VectorStore = request.app.state.vector_store
    process_vector_cleanup_outbox(session_factory, vector_store)

    clear_session_cookies(response, settings)
    return SessionDeleteResponse(status="deleted", session_id=session_id)
