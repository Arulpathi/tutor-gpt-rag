"""Server-issued anonymous session credentials, CSRF/Origin checks, and cleanup."""

import hashlib
import hmac
import secrets
from datetime import UTC, datetime, timedelta
from typing import Literal
from uuid import UUID

from fastapi import Depends, Request, Response
from sqlalchemy import delete, select, update
from sqlalchemy.orm import Session

from backend.app.core.config import Settings, resolve_session_limits
from backend.app.core.errors import ForbiddenError, UnauthorizedError
from backend.app.rag.bm25 import SessionBM25Cache
from backend.app.storage.database import get_db
from backend.app.storage.models import DocumentRecord, SessionRecord, utc_now
from backend.app.storage.outbox import enqueue_vector_cleanup

_STATE_CHANGING_METHODS = {"POST", "PUT", "PATCH", "DELETE"}


def ensure_utc(dt: datetime) -> datetime:
    """Normalize naive SQLite or aware PostgreSQL datetimes to UTC."""
    if dt.tzinfo is None:
        return dt.replace(tzinfo=UTC)
    return dt.astimezone(UTC)


def hash_session_token(raw_token: str, secret: str) -> str:
    """Derive a non-reversible HMAC-SHA256 digest for storing session tokens."""
    return hmac.new(secret.encode("utf-8"), raw_token.encode("utf-8"), hashlib.sha256).hexdigest()


def generate_session_credentials() -> tuple[str, str]:
    """Generate cryptographically random session and CSRF tokens."""
    return secrets.token_urlsafe(32), secrets.token_urlsafe(24)


def get_client_identifier(request: Request) -> str:
    """Extract client host identifier safely for rate-limit bucketing."""
    if request.client and request.client.host:
        return request.client.host
    return "unknown"


def set_session_cookies(
    response: Response,
    *,
    raw_token: str,
    csrf_token: str,
    settings: Settings,
    max_age_seconds: int | None = None,
) -> None:
    """Attach HttpOnly session cookie and readable CSRF double-submit cookie."""
    ttl = max_age_seconds if max_age_seconds is not None else settings.session_ttl_seconds
    response.set_cookie(
        key=settings.session_cookie_name,
        value=raw_token,
        max_age=ttl,
        httponly=True,
        secure=settings.session_cookie_secure,
        samesite=settings.session_cookie_samesite,
        path="/",
    )
    response.set_cookie(
        key=settings.session_csrf_cookie_name,
        value=csrf_token,
        max_age=ttl,
        httponly=False,
        secure=settings.session_cookie_secure,
        samesite=settings.session_cookie_samesite,
        path="/",
    )


def clear_session_cookies(response: Response, settings: Settings) -> None:
    """Expire session and CSRF cookies on logout or invalidation."""
    response.delete_cookie(
        key=settings.session_cookie_name,
        httponly=True,
        secure=settings.session_cookie_secure,
        samesite=settings.session_cookie_samesite,
        path="/",
    )
    response.delete_cookie(
        key=settings.session_csrf_cookie_name,
        httponly=False,
        secure=settings.session_cookie_secure,
        samesite=settings.session_cookie_samesite,
        path="/",
    )


def purge_expired_sessions(
    db: Session,
    *,
    now: datetime | None = None,
    collection_name: str | None = None,
    bm25_cache: SessionBM25Cache | None = None,
) -> int:
    """Delete expired sessions and enqueue vector cleanup + cache invalidation."""
    cutoff = now or utc_now()
    expired_ids = list(
        db.scalars(select(SessionRecord.id).where(SessionRecord.expires_at <= cutoff))
    )
    if not expired_ids:
        return 0

    if collection_name:
        for sid in expired_ids:
            enqueue_vector_cleanup(
                db,
                session_id=sid,
                document_id=None,
                collection_name=collection_name,
                reason="session_expired",
            )

    result = db.execute(delete(SessionRecord).where(SessionRecord.id.in_(expired_ids)))
    db.commit()

    if bm25_cache is not None:
        for sid in expired_ids:
            bm25_cache.invalidate_session(sid)

    return int(result.rowcount or 0)


def recover_stale_documents(
    db: Session,
    *,
    stale_after_seconds: int,
    now: datetime | None = None,
    collection_name: str | None = None,
) -> int:
    """Transition interrupted uploaded/parsing/indexing documents to failed state."""
    current_time = now or utc_now()
    cutoff = current_time - timedelta(seconds=stale_after_seconds)

    parse_res = db.execute(
        update(DocumentRecord)
        .where(
            DocumentRecord.status.in_(("uploaded", "parsing")),
            DocumentRecord.updated_at <= cutoff,
        )
        .values(
            status="failed",
            failure_stage="parsing",
            error_code="INTERRUPTED_PROCESSING",
            error_message="Document processing was interrupted before completion.",
            updated_at=current_time,
        )
    )

    stale_indexing_rows = db.execute(
        select(
            DocumentRecord.id,
            DocumentRecord.session_id,
            DocumentRecord.indexing_generation,
        ).where(
            DocumentRecord.status == "indexing",
            DocumentRecord.updated_at <= cutoff,
        )
    ).all()

    index_count = 0
    if stale_indexing_rows:
        stale_ids = [row[0] for row in stale_indexing_rows]
        if collection_name:
            for doc_id, sess_id, generation in stale_indexing_rows:
                enqueue_vector_cleanup(
                    db,
                    session_id=sess_id,
                    document_id=doc_id,
                    indexing_generation=generation,
                    collection_name=collection_name,
                    reason="failed_indexing",
                )
        idx_res = db.execute(
            update(DocumentRecord)
            .where(DocumentRecord.id.in_(stale_ids))
            .values(
                status="failed",
                failure_stage="indexing",
                error_code="INTERRUPTED_INDEXING",
                error_message="Document indexing was interrupted before completion.",
                updated_at=current_time,
            )
        )
        index_count = int(idx_res.rowcount or 0)

    db.commit()
    return int(parse_res.rowcount or 0) + index_count


def create_new_session(
    db: Session,
    settings: Settings,
    *,
    mode: Literal["demo", "personal"] = "demo",
) -> tuple[SessionRecord, str]:
    """Create and persist an anonymous session with immutable mode; return (record, raw_token)."""
    raw_token, csrf_token = generate_session_credentials()
    now = utc_now()
    limits = resolve_session_limits(settings, mode)
    expires_at = now + timedelta(seconds=limits.ttl_seconds)
    record = SessionRecord(
        token_hash=hash_session_token(raw_token, settings.effective_session_secret),
        csrf_token=csrf_token,
        mode=mode,
        ai_questions_used=0,
        created_at=now,
        expires_at=expires_at,
        last_seen_at=now,
    )
    db.add(record)
    db.commit()
    db.refresh(record)
    return record, raw_token


def verify_request_origin(request: Request, settings: Settings) -> None:
    """Reject cross-site Origin or Sec-Fetch-Site requests on sensitive mutations."""
    sec_fetch_site = (request.headers.get("Sec-Fetch-Site") or "").strip().lower()
    if sec_fetch_site == "cross-site":
        raise ForbiddenError(
            "Cross-site state-changing request rejected.",
            error_code="CSRF_ORIGIN_DENIED",
        )

    origin = (request.headers.get("Origin") or "").strip()
    if origin:
        request_origin = f"{request.url.scheme}://{request.url.netloc}"
        allowed = set(settings.allowed_origins) | {request_origin}
        if "*" not in allowed and origin not in allowed:
            raise ForbiddenError(
                "Request origin is not permitted.",
                error_code="CSRF_ORIGIN_DENIED",
            )


def _extract_bearer_token(request: Request) -> str | None:
    auth_header = request.headers.get("Authorization")
    if not auth_header:
        return None
    parts = auth_header.split(" ", 1)
    if len(parts) == 2 and parts[0].lower() == "bearer" and parts[1].strip():
        return parts[1].strip()
    return None


def _verify_origin_and_csrf(
    request: Request,
    session: SessionRecord,
    settings: Settings,
) -> None:
    if request.method.upper() not in _STATE_CHANGING_METHODS:
        return

    verify_request_origin(request, settings)

    csrf_header = (request.headers.get("X-CSRF-Token") or "").strip()
    csrf_cookie = (request.cookies.get(settings.session_csrf_cookie_name) or "").strip()
    if not csrf_header or not hmac.compare_digest(csrf_header, session.csrf_token):
        raise ForbiddenError("Missing or invalid CSRF token.", error_code="CSRF_VALIDATION_FAILED")
    if csrf_cookie and not hmac.compare_digest(csrf_cookie, session.csrf_token):
        raise ForbiddenError("Mismatched CSRF cookie.", error_code="CSRF_VALIDATION_FAILED")


def get_current_session(
    request: Request,
    db: Session = Depends(get_db),
) -> SessionRecord:
    """Authenticate current request using server-issued bearer token or HttpOnly cookie."""
    settings: Settings = request.app.state.settings
    bm25_cache: SessionBM25Cache | None = getattr(request.app.state, "bm25_cache", None)
    bearer_token = _extract_bearer_token(request)
    cookie_token = request.cookies.get(settings.session_cookie_name)

    # Prefer HttpOnly cookie session when present so gateway Authorization headers
    # (e.g., private Hugging Face Space tokens) cannot override browser cookie auth.
    using_cookie = False
    if cookie_token:
        raw_token = cookie_token
        using_cookie = True
    else:
        raw_token = bearer_token

    if not raw_token:
        raise UnauthorizedError("Valid session credentials are required.")

    token_digest = hash_session_token(raw_token, settings.effective_session_secret)
    session = db.scalar(select(SessionRecord).where(SessionRecord.token_hash == token_digest))
    if session is None:
        raise UnauthorizedError("Invalid or expired session credentials.")

    now = utc_now()
    if ensure_utc(session.expires_at) <= now:
        expired_id: UUID = session.id
        enqueue_vector_cleanup(
            db,
            session_id=expired_id,
            document_id=None,
            collection_name=settings.vector_collection_name,
            reason="session_expired",
        )
        db.delete(session)
        db.commit()
        if bm25_cache is not None:
            bm25_cache.invalidate_session(expired_id)
        raise UnauthorizedError("Session has expired. Please create a new session.")

    if using_cookie:
        _verify_origin_and_csrf(request, session, settings)

    session.last_seen_at = now
    db.commit()
    return session
