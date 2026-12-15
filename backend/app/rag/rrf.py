"""Reciprocal Rank Fusion (RRF) combining dense and BM25 candidates deterministically."""

from collections.abc import Sequence
from dataclasses import dataclass
from uuid import UUID

from backend.app.rag.bm25 import BM25SearchHit
from backend.app.storage.vector_store import VectorSearchHit


@dataclass(frozen=True, slots=True)
class FusedCandidate:
    """Canonical fused retrieval candidate preserving both signal scores and 1-based ranks."""

    chunk_id: UUID
    document_id: UUID
    page_number: int
    chunk_index: int
    dense_score: float | None
    dense_rank: int | None
    bm25_score: float | None
    bm25_rank: int | None
    rrf_score: float


def fuse_rrf(
    dense_hits: Sequence[VectorSearchHit],
    bm25_hits: Sequence[BM25SearchHit],
    *,
    rrf_k: int = 60,
    top_k: int = 5,
) -> list[FusedCandidate]:
    """Fuse dense and BM25 candidates by canonical chunk_id using 1-based RRF ranks."""
    if rrf_k <= 0:
        raise ValueError("rrf_k must be positive")
    if top_k <= 0:
        return []

    unique_dense: list[VectorSearchHit] = []
    seen_dense: set[UUID] = set()
    for hit in dense_hits:
        if hit.chunk_id not in seen_dense:
            seen_dense.add(hit.chunk_id)
            unique_dense.append(hit)

    unique_bm25: list[BM25SearchHit] = []
    seen_bm25: set[UUID] = set()
    for hit in bm25_hits:
        if hit.chunk_id not in seen_bm25:
            seen_bm25.add(hit.chunk_id)
            unique_bm25.append(hit)

    by_chunk: dict[UUID, dict[str, object]] = {}

    for rank_idx, hit in enumerate(unique_dense, start=1):
        by_chunk[hit.chunk_id] = {
            "chunk_id": hit.chunk_id,
            "document_id": hit.document_id,
            "page_number": hit.page_number,
            "chunk_index": hit.chunk_index,
            "dense_score": hit.score,
            "dense_rank": rank_idx,
            "bm25_score": None,
            "bm25_rank": None,
            "rrf_score": 1.0 / (rrf_k + rank_idx),
        }

    for rank_idx, hit in enumerate(unique_bm25, start=1):
        contrib = 1.0 / (rrf_k + rank_idx)
        entry = by_chunk.get(hit.chunk_id)
        if entry is None:
            by_chunk[hit.chunk_id] = {
                "chunk_id": hit.chunk_id,
                "document_id": hit.document_id,
                "page_number": hit.page_number,
                "chunk_index": hit.chunk_index,
                "dense_score": None,
                "dense_rank": None,
                "bm25_score": hit.score,
                "bm25_rank": rank_idx,
                "rrf_score": contrib,
            }
        elif entry["bm25_rank"] is None:
            entry["bm25_score"] = hit.score
            entry["bm25_rank"] = rank_idx
            entry["rrf_score"] = float(entry["rrf_score"]) + contrib

    fused = [
        FusedCandidate(
            chunk_id=item["chunk_id"],  # type: ignore[arg-type]
            document_id=item["document_id"],  # type: ignore[arg-type]
            page_number=int(item["page_number"]),  # type: ignore[arg-type]
            chunk_index=int(item["chunk_index"]),  # type: ignore[arg-type]
            dense_score=item["dense_score"],  # type: ignore[arg-type]
            dense_rank=item["dense_rank"],  # type: ignore[arg-type]
            bm25_score=item["bm25_score"],  # type: ignore[arg-type]
            bm25_rank=item["bm25_rank"],  # type: ignore[arg-type]
            rrf_score=float(item["rrf_score"]),  # type: ignore[arg-type]
        )
        for item in by_chunk.values()
    ]

    def _sort_key(c: FusedCandidate) -> tuple[float, int, int, int, str]:
        ranks = [r for r in (c.dense_rank, c.bm25_rank) if r is not None]
        best_rank = min(ranks) if ranks else 10**9
        return (-c.rrf_score, best_rank, c.page_number, c.chunk_index, str(c.chunk_id))

    fused.sort(key=_sort_key)
    return fused[:top_k]
