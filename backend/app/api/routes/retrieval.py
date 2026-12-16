"""Authenticated dense, BM25, and hybrid RRF retrieval endpoints."""

import asyncio
from functools import partial

import anyio
from fastapi import APIRouter, Depends, Request, status
from sqlalchemy.orm import Session, sessionmaker

from backend.app.core.config import Settings
from backend.app.core.errors import ServiceBusyError
from backend.app.core.security import get_current_session
from backend.app.providers.embeddings import EmbeddingProvider
from backend.app.rag.bm25 import SessionBM25Cache
from backend.app.rag.retrieval_service import execute_retrieval_search
from backend.app.schemas.retrieval import RetrievalSearchRequest, RetrievalSearchResponse
from backend.app.storage.database import get_db
from backend.app.storage.models import SessionRecord
from backend.app.storage.vector_store import QdrantVectorStore

router = APIRouter(prefix="/api/v1/retrieval", tags=["retrieval"])


@router.post("/search", response_model=RetrievalSearchResponse, status_code=status.HTTP_200_OK)
async def search_evidence(
    request: Request,
    payload: RetrievalSearchRequest,
    session: SessionRecord = Depends(get_current_session),
    db: Session = Depends(get_db),
) -> RetrievalSearchResponse:
    """Search indexed evidence for the authenticated session without LLM generation."""
    del db
    settings: Settings = request.app.state.settings
    session_factory: sessionmaker[Session] = request.app.state.db_session_factory
    embedding_provider: EmbeddingProvider = request.app.state.embedding_provider
    vector_store: QdrantVectorStore = request.app.state.vector_store
    bm25_cache: SessionBM25Cache = request.app.state.bm25_cache

    semaphore: asyncio.Semaphore | None = request.app.state.retrieval_semaphore
    if semaphore is not None:
        try:
            await asyncio.wait_for(semaphore.acquire(), timeout=0.05)
        except TimeoutError as exc:
            raise ServiceBusyError("Search capacity is busy. Please retry shortly.") from exc

    try:
        return await anyio.to_thread.run_sync(
            partial(
                execute_retrieval_search,
                session_factory,
                session_id=session.id,
                query=payload.query,
                requested_document_ids=payload.document_ids,
                retrieval_mode=payload.retrieval_mode,
                top_k=payload.top_k,
                settings=settings,
                embedding_provider=embedding_provider,
                vector_store=vector_store,
                bm25_cache=bm25_cache,
            )
        )
    finally:
        if semaphore is not None:
            semaphore.release()
