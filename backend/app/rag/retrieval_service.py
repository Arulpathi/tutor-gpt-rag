"""Session-scoped dense, BM25, and hybrid RRF retrieval service with PG revalidation."""

import time
from collections.abc import Sequence
from dataclasses import dataclass
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

from backend.app.core.config import Settings
from backend.app.core.errors import ConflictError, NotFoundError, UnprocessableEntityError
from backend.app.providers.embeddings import EmbeddingProvider
from backend.app.rag.bm25 import BM25CorpusEntry, BM25Index, BM25SearchHit, SessionBM25Cache
from backend.app.rag.rrf import FusedCandidate, fuse_rrf
from backend.app.schemas.retrieval import RetrievalSearchResponse, RetrievedEvidenceItem
from backend.app.storage.models import DocumentChunkRecord, DocumentRecord
from backend.app.storage.vector_store import QdrantVectorStore, VectorSearchHit


@dataclass(frozen=True, slots=True)
class _RevalidatedChunk:
    chunk_id: UUID
    chunk_uid: str
    document_id: UUID
    filename: str
    page_number: int
    chunk_index: int
    char_start: int
    char_end: int
    text: str


def _resolve_ready_documents(
    db: Session,
    *,
    session_id: UUID,
    requested_document_ids: Sequence[UUID] | None,
) -> list[DocumentRecord]:
    if requested_document_ids is not None:
        unique_ids = list(dict.fromkeys(requested_document_ids))
        docs = list(
            db.scalars(
                select(DocumentRecord).where(
                    DocumentRecord.session_id == session_id,
                    DocumentRecord.id.in_(unique_ids),
                )
            )
        )
        if len(docs) != len(unique_ids):
            raise NotFoundError("Document not found.", error_code="DOCUMENT_NOT_FOUND")
        not_ready = [d for d in docs if d.status != "ready"]
        if not_ready:
            raise ConflictError(
                "One or more selected documents are not indexed yet.",
                error_code="DOCUMENT_NOT_READY",
            )
        return docs

    ready_docs = list(
        db.scalars(
            select(DocumentRecord)
            .where(
                DocumentRecord.session_id == session_id,
                DocumentRecord.status == "ready",
            )
            .order_by(DocumentRecord.created_at.asc())
        )
    )
    if not ready_docs:
        raise ConflictError(
            "No indexed documents are available in the current session.",
            error_code="NO_INDEXED_DOCUMENTS",
        )
    return ready_docs


def _get_or_build_bm25_index(
    db: Session,
    *,
    session_id: UUID,
    ready_docs: Sequence[DocumentRecord],
    bm25_cache: SessionBM25Cache,
) -> BM25Index:
    version_key = tuple(
        sorted((str(d.id), d.updated_at.isoformat(), d.indexed_chunk_count) for d in ready_docs)
    )
    cached = bm25_cache.get_if_fresh(session_id, version_key=version_key)
    if cached is not None:
        return cached

    ready_doc_ids = [d.id for d in ready_docs]
    rows = list(
        db.scalars(
            select(DocumentChunkRecord)
            .where(DocumentChunkRecord.document_id.in_(ready_doc_ids))
            .order_by(DocumentChunkRecord.document_id.asc(), DocumentChunkRecord.chunk_index.asc())
        )
    )
    entries = [
        BM25CorpusEntry(
            chunk_id=row.id,
            document_id=row.document_id,
            page_number=row.page_number,
            chunk_index=row.chunk_index,
            text=row.text,
        )
        for row in rows
    ]
    return bm25_cache.put(session_id, version_key=version_key, entries=entries)


def _revalidate_chunks_in_postgres(
    db: Session,
    *,
    session_id: UUID,
    allowed_doc_ids: Sequence[UUID],
    candidate_chunk_ids: Sequence[UUID],
) -> dict[UUID, _RevalidatedChunk]:
    if not candidate_chunk_ids:
        return {}
    rows = db.execute(
        select(DocumentChunkRecord, DocumentRecord.filename)
        .join(DocumentRecord, DocumentChunkRecord.document_id == DocumentRecord.id)
        .where(
            DocumentRecord.session_id == session_id,
            DocumentRecord.status == "ready",
            DocumentRecord.id.in_(allowed_doc_ids),
            DocumentChunkRecord.id.in_(candidate_chunk_ids),
        )
    ).all()
    return {
        chunk.id: _RevalidatedChunk(
            chunk_id=chunk.id,
            chunk_uid=chunk.chunk_uid,
            document_id=chunk.document_id,
            filename=filename,
            page_number=chunk.page_number,
            chunk_index=chunk.chunk_index,
            char_start=chunk.char_start,
            char_end=chunk.char_end,
            text=chunk.text,
        )
        for chunk, filename in rows
    }


def execute_retrieval_search(
    session_factory: sessionmaker[Session],
    *,
    session_id: UUID,
    query: str,
    requested_document_ids: Sequence[UUID] | None,
    retrieval_mode: str,
    top_k: int,
    settings: Settings,
    embedding_provider: EmbeddingProvider,
    vector_store: QdrantVectorStore,
    bm25_cache: SessionBM25Cache,
) -> RetrievalSearchResponse:
    """Execute dense, bm25, or hybrid retrieval with strict PG ownership revalidation."""
    cleaned_query = query.strip()
    if len(cleaned_query) > settings.retrieval_max_query_chars:
        raise UnprocessableEntityError(
            f"Query exceeds maximum length ({settings.retrieval_max_query_chars} chars).",
            error_code="QUERY_TOO_LONG",
        )
    if top_k > settings.retrieval_max_top_k:
        raise UnprocessableEntityError(
            f"top_k cannot exceed {settings.retrieval_max_top_k}.",
            error_code="INVALID_TOP_K",
        )

    started = time.perf_counter()

    with session_factory() as db:
        ready_docs = _resolve_ready_documents(
            db,
            session_id=session_id,
            requested_document_ids=requested_document_ids,
        )
        allowed_doc_ids = [d.id for d in ready_docs]
        bm25_index = (
            _get_or_build_bm25_index(
                db,
                session_id=session_id,
                ready_docs=ready_docs,
                bm25_cache=bm25_cache,
            )
            if retrieval_mode in ("bm25", "hybrid")
            else None
        )

    dense_hits: list[VectorSearchHit] = []
    bm25_hits: list[BM25SearchHit] = []
    candidate_limit = max(settings.retrieval_candidate_k, top_k)

    if retrieval_mode in ("dense", "hybrid"):
        query_vec = embedding_provider.embed_query(cleaned_query)
        dense_hits = vector_store.search(
            query_vector=query_vec,
            session_id=session_id,
            allowed_document_ids=allowed_doc_ids,
            limit=candidate_limit,
            timeout_seconds=settings.retrieval_timeout_seconds,
        )

    if retrieval_mode in ("bm25", "hybrid") and bm25_index is not None:
        bm25_hits = bm25_index.search(
            cleaned_query,
            allowed_document_ids=set(allowed_doc_ids),
            limit=candidate_limit,
        )

    # Collect raw IDs and revalidate against authoritative PostgreSQL before final ranking.
    raw_candidate_ids: list[UUID] = []
    seen_ids: set[UUID] = set()
    for hit_id in [h.chunk_id for h in dense_hits] + [h.chunk_id for h in bm25_hits]:
        if hit_id not in seen_ids:
            seen_ids.add(hit_id)
            raw_candidate_ids.append(hit_id)

    with session_factory() as db:
        canonical_map = _revalidate_chunks_in_postgres(
            db,
            session_id=session_id,
            allowed_doc_ids=allowed_doc_ids,
            candidate_chunk_ids=raw_candidate_ids,
        )

    valid_dense = [h for h in dense_hits if h.chunk_id in canonical_map]
    valid_bm25 = [h for h in bm25_hits if h.chunk_id in canonical_map]

    items: list[RetrievedEvidenceItem] = []
    if retrieval_mode == "dense":
        for rank_idx, hit in enumerate(valid_dense[:top_k], start=1):
            meta = canonical_map[hit.chunk_id]
            items.append(
                RetrievedEvidenceItem(
                    rank=rank_idx,
                    chunk_id=meta.chunk_id,
                    chunk_uid=meta.chunk_uid,
                    document_id=meta.document_id,
                    filename=meta.filename,
                    page_number=meta.page_number,
                    chunk_index=meta.chunk_index,
                    char_start=meta.char_start,
                    char_end=meta.char_end,
                    text=meta.text,
                    dense_score=hit.score,
                    dense_rank=rank_idx,
                )
            )
    elif retrieval_mode == "bm25":
        for rank_idx, hit in enumerate(valid_bm25[:top_k], start=1):
            meta = canonical_map[hit.chunk_id]
            items.append(
                RetrievedEvidenceItem(
                    rank=rank_idx,
                    chunk_id=meta.chunk_id,
                    chunk_uid=meta.chunk_uid,
                    document_id=meta.document_id,
                    filename=meta.filename,
                    page_number=meta.page_number,
                    chunk_index=meta.chunk_index,
                    char_start=meta.char_start,
                    char_end=meta.char_end,
                    text=meta.text,
                    bm25_score=hit.score,
                    bm25_rank=rank_idx,
                )
            )
    else:
        fused: list[FusedCandidate] = fuse_rrf(
            valid_dense,
            valid_bm25,
            rrf_k=settings.retrieval_rrf_k,
            top_k=top_k,
        )
        for rank_idx, cand in enumerate(fused, start=1):
            meta = canonical_map[cand.chunk_id]
            items.append(
                RetrievedEvidenceItem(
                    rank=rank_idx,
                    chunk_id=meta.chunk_id,
                    chunk_uid=meta.chunk_uid,
                    document_id=meta.document_id,
                    filename=meta.filename,
                    page_number=meta.page_number,
                    chunk_index=meta.chunk_index,
                    char_start=meta.char_start,
                    char_end=meta.char_end,
                    text=meta.text,
                    dense_score=cand.dense_score,
                    dense_rank=cand.dense_rank,
                    bm25_score=cand.bm25_score,
                    bm25_rank=cand.bm25_rank,
                    rrf_score=cand.rrf_score,
                )
            )

    latency_ms = round((time.perf_counter() - started) * 1000.0, 2)
    return RetrievalSearchResponse(
        retrieval_mode=retrieval_mode,  # type: ignore[arg-type]
        top_k=top_k,
        retrieval_latency_ms=latency_ms,
        results=items,
    )
