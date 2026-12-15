"""Durable vector-cleanup outbox for PostgreSQL-to-Qdrant eventual consistency."""

import logging
from datetime import timedelta
from uuid import UUID

from sqlalchemy import delete, select
from sqlalchemy.orm import Session, sessionmaker

from backend.app.storage.models import VectorCleanupOutbox, utc_now
from backend.app.storage.vector_store import QdrantVectorStore

logger = logging.getLogger(__name__)


def enqueue_vector_cleanup(
    db: Session,
    *,
    session_id: UUID,
    document_id: UUID | None,
    collection_name: str,
    reason: str,
    indexing_generation: int | None = None,
) -> VectorCleanupOutbox:
    """Enqueue a cleanup record inside the active PostgreSQL transaction."""
    row = VectorCleanupOutbox(
        session_id=session_id,
        document_id=document_id,
        indexing_generation=indexing_generation,
        collection_name=collection_name,
        reason=reason,
        attempts=0,
        created_at=utc_now(),
        next_retry_at=utc_now(),
    )
    db.add(row)
    return row


def process_vector_cleanup_outbox(
    session_factory: sessionmaker[Session],
    vector_store: QdrantVectorStore,
    *,
    limit: int = 50,
    ignore_backoff: bool = False,
) -> int:
    """Execute due Qdrant vector cleanup jobs idempotently and record retries on failure."""
    now = utc_now()
    with session_factory() as db:
        stmt = (
            select(VectorCleanupOutbox).order_by(VectorCleanupOutbox.created_at.asc()).limit(limit)
        )
        if not ignore_backoff:
            stmt = stmt.where(VectorCleanupOutbox.next_retry_at <= now)
        pending = list(db.scalars(stmt))

    completed = 0
    for item in pending:
        try:
            if item.document_id is not None:
                vector_store.delete_document_vectors(
                    session_id=item.session_id,
                    document_id=item.document_id,
                    indexing_generation=item.indexing_generation,
                    collection_name=item.collection_name,
                )
            else:
                vector_store.delete_session_vectors(
                    session_id=item.session_id,
                    collection_name=item.collection_name,
                )
        except Exception as exc:
            logger.warning(
                "Vector cleanup outbox retry scheduled id=%s reason=%s err=%s",
                item.id,
                item.reason,
                type(exc).__name__,
            )
            with session_factory() as db:
                row = db.scalar(
                    select(VectorCleanupOutbox).where(VectorCleanupOutbox.id == item.id)
                )
                if row is not None:
                    row.attempts += 1
                    row.last_error = type(exc).__name__[:300]
                    backoff_sec = min(300, 5 * (2 ** min(row.attempts, 6)))
                    row.next_retry_at = utc_now() + timedelta(seconds=backoff_sec)
                    db.commit()
            continue

        with session_factory() as db:
            db.execute(delete(VectorCleanupOutbox).where(VectorCleanupOutbox.id == item.id))
            db.commit()
        completed += 1
    return completed
