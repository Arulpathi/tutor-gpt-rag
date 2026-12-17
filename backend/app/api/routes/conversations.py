"""Authenticated conversation CRUD and citation-verified grounded chat endpoints."""

import asyncio
import json
from functools import partial
from uuid import UUID

import anyio
from fastapi import APIRouter, Depends, Query, Request, status
from fastapi.responses import StreamingResponse
from sqlalchemy import func, select
from sqlalchemy.orm import Session, sessionmaker

from backend.app.core.config import Settings
from backend.app.core.errors import (
    AppError,
    NotFoundError,
    ServiceBusyError,
    UnauthorizedError,
    UnprocessableEntityError,
)
from backend.app.core.rate_limit import SlidingWindowRateLimiter
from backend.app.core.security import ensure_utc, get_current_session
from backend.app.providers.embeddings import EmbeddingProvider
from backend.app.providers.llm import LLMProvider
from backend.app.rag.bm25 import SessionBM25Cache
from backend.app.rag.chat_service import (
    ConversationTurnGuard,
    dump_uuid_list,
    execute_grounded_chat,
    parse_uuid_list,
)
from backend.app.rag.general_chat import execute_general_chat
from backend.app.schemas.conversations import (
    ChatRequest,
    ChatResponse,
    ConversationCreateRequest,
    ConversationDeleteResponse,
    ConversationDetailResponse,
    ConversationListResponse,
    ConversationMessageResponse,
    ConversationSummaryResponse,
    VerifiedCitation,
)
from backend.app.storage.database import get_db
from backend.app.storage.models import (
    ConversationMessageRecord,
    ConversationRecord,
    DocumentRecord,
    SessionRecord,
    utc_now,
)
from backend.app.storage.vector_store import QdrantVectorStore

router = APIRouter(prefix="/api/v1", tags=["conversations", "chat"])


def _to_summary(conv: ConversationRecord) -> ConversationSummaryResponse:
    return ConversationSummaryResponse(
        id=conv.id,
        title=conv.title,
        chat_mode=conv.chat_mode,  # type: ignore[arg-type]
        selected_document_ids=parse_uuid_list(conv.selected_document_ids_json),
        message_count=conv.message_count,
        created_at=conv.created_at,
        updated_at=conv.updated_at,
    )


def _to_message_response(msg: ConversationMessageRecord) -> ConversationMessageResponse:
    try:
        raw_cits = json.loads(msg.citations_json)
        citations = [VerifiedCitation.model_validate(item) for item in raw_cits]
    except Exception:
        citations = []
    return ConversationMessageResponse(
        id=msg.id,
        conversation_id=msg.conversation_id,
        sequence_number=msg.sequence_number,
        role=msg.role,  # type: ignore[arg-type]
        content=msg.content,
        selected_document_ids=parse_uuid_list(msg.selected_document_ids_json),
        answer_status=msg.answer_status,  # type: ignore[arg-type]
        citations=citations,
        retrieval_mode=msg.retrieval_mode,
        provider=msg.provider,
        model=msg.model,
        outbound_attempts=msg.outbound_attempts,
        prompt_tokens=msg.prompt_tokens,
        completion_tokens=msg.completion_tokens,
        total_tokens=msg.total_tokens,
        retrieval_latency_ms=msg.retrieval_latency_ms,
        generation_latency_ms=msg.generation_latency_ms,
        error_code=msg.error_code,
        created_at=msg.created_at,
    )


@router.post(
    "/conversations",
    response_model=ConversationSummaryResponse,
    status_code=status.HTTP_201_CREATED,
)
def create_conversation(
    payload: ConversationCreateRequest,
    request: Request,
    session: SessionRecord = Depends(get_current_session),
    db: Session = Depends(get_db),
) -> ConversationSummaryResponse:
    """Create a session-owned conversation atomically enforcing session conversation quotas."""
    settings: Settings = request.app.state.settings
    session_row = db.scalar(
        select(SessionRecord).where(SessionRecord.id == session.id).with_for_update()
    )
    now = utc_now()
    if session_row is None or ensure_utc(session_row.expires_at) <= now:
        raise UnauthorizedError("Session expired or invalid.")

    existing_count = int(
        db.scalar(
            select(func.count(ConversationRecord.id)).where(
                ConversationRecord.session_id == session.id
            )
        )
        or 0
    )
    if existing_count >= settings.max_conversations_per_session:
        raise UnprocessableEntityError(
            f"Maximum limit of {settings.max_conversations_per_session} conversations reached.",
            error_code="CONVERSATION_QUOTA_EXCEEDED",
        )

    if payload.chat_mode == "general" and payload.document_ids:
        raise UnprocessableEntityError(
            "General chat cannot include documents.", error_code="GENERAL_DOCUMENT_SCOPE_FORBIDDEN"
        )
    unique_doc_ids = list(dict.fromkeys(payload.document_ids))
    if unique_doc_ids:
        owned_docs = list(
            db.scalars(
                select(DocumentRecord.id).where(
                    DocumentRecord.session_id == session.id,
                    DocumentRecord.id.in_(unique_doc_ids),
                )
            )
        )
        if len(owned_docs) != len(unique_doc_ids):
            raise NotFoundError("Document not found.", error_code="DOCUMENT_NOT_FOUND")

    conv = ConversationRecord(
        session_id=session.id,
        title=payload.title,
        chat_mode=payload.chat_mode,
        selected_document_ids_json=dump_uuid_list(unique_doc_ids),
        message_count=0,
        created_at=now,
        updated_at=now,
    )
    db.add(conv)
    db.commit()
    db.refresh(conv)
    return _to_summary(conv)


@router.get(
    "/conversations",
    response_model=ConversationListResponse,
    status_code=status.HTTP_200_OK,
)
def list_conversations(
    limit: int = Query(default=20, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
    session: SessionRecord = Depends(get_current_session),
    db: Session = Depends(get_db),
) -> ConversationListResponse:
    """List paginated conversations owned by the active session."""
    total = int(
        db.scalar(
            select(func.count(ConversationRecord.id)).where(
                ConversationRecord.session_id == session.id
            )
        )
        or 0
    )
    rows = list(
        db.scalars(
            select(ConversationRecord)
            .where(ConversationRecord.session_id == session.id)
            .order_by(ConversationRecord.updated_at.desc())
            .offset(offset)
            .limit(limit)
        )
    )
    return ConversationListResponse(
        items=[_to_summary(row) for row in rows],
        total=total,
        limit=limit,
        offset=offset,
    )


@router.get(
    "/conversations/{conversation_id}",
    response_model=ConversationDetailResponse,
    status_code=status.HTTP_200_OK,
)
def get_conversation(
    conversation_id: UUID,
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
    session: SessionRecord = Depends(get_current_session),
    db: Session = Depends(get_db),
) -> ConversationDetailResponse:
    """Fetch one owned conversation and bounded chronological messages."""
    conv = db.scalar(
        select(ConversationRecord).where(
            ConversationRecord.id == conversation_id,
            ConversationRecord.session_id == session.id,
        )
    )
    if conv is None:
        raise NotFoundError("Conversation not found.", error_code="CONVERSATION_NOT_FOUND")

    total_messages = int(
        db.scalar(
            select(func.count(ConversationMessageRecord.id)).where(
                ConversationMessageRecord.conversation_id == conv.id
            )
        )
        or 0
    )
    msgs = list(
        db.scalars(
            select(ConversationMessageRecord)
            .where(ConversationMessageRecord.conversation_id == conv.id)
            .order_by(ConversationMessageRecord.sequence_number.asc())
            .offset(offset)
            .limit(limit)
        )
    )
    return ConversationDetailResponse(
        conversation=_to_summary(conv),
        messages=[_to_message_response(m) for m in msgs],
        total_messages=total_messages,
        limit=limit,
        offset=offset,
    )


@router.delete(
    "/conversations/{conversation_id}",
    response_model=ConversationDeleteResponse,
    status_code=status.HTTP_200_OK,
)
def delete_conversation(
    conversation_id: UUID,
    session: SessionRecord = Depends(get_current_session),
    db: Session = Depends(get_db),
) -> ConversationDeleteResponse:
    """Delete an owned conversation and cascade-delete its messages."""
    conv = db.scalar(
        select(ConversationRecord).where(
            ConversationRecord.id == conversation_id,
            ConversationRecord.session_id == session.id,
        )
    )
    if conv is None:
        raise NotFoundError("Conversation not found.", error_code="CONVERSATION_NOT_FOUND")
    db.delete(conv)
    db.commit()
    return ConversationDeleteResponse(status="deleted", conversation_id=conversation_id)


@router.post("/chat", response_model=ChatResponse, status_code=status.HTTP_200_OK)
async def chat_with_documents(
    request: Request,
    payload: ChatRequest,
    session: SessionRecord = Depends(get_current_session),
    db: Session = Depends(get_db),
) -> ChatResponse | StreamingResponse:
    """Execute multi-turn retrieval-grounded LLM Q&A with deterministic citation validation."""
    del db
    settings: Settings = request.app.state.settings
    session_factory: sessionmaker[Session] = request.app.state.db_session_factory
    embedding_provider: EmbeddingProvider = request.app.state.embedding_provider
    vector_store: QdrantVectorStore = request.app.state.vector_store
    bm25_cache: SessionBM25Cache = request.app.state.bm25_cache
    llm_provider: LLMProvider = request.app.state.llm_provider
    rate_limiter: SlidingWindowRateLimiter = request.app.state.rate_limiter
    semaphore: asyncio.Semaphore = request.app.state.llm_semaphore
    conversation_guard: ConversationTurnGuard | None = getattr(
        request.app.state, "conversation_turn_guard", None
    )

    session_id = session.id

    async def run_turn(emit=None) -> ChatResponse:
        try:
            await asyncio.wait_for(semaphore.acquire(), timeout=0.05)
        except TimeoutError as exc:
            raise ServiceBusyError(
                "LLM generation capacity is currently busy. Please retry shortly."
            ) from exc
        try:
            if payload.chat_mode == "general":
                return await anyio.to_thread.run_sync(
                    partial(
                        execute_general_chat,
                        session_factory,
                        session_id=session_id,
                        payload=payload,
                        settings=settings,
                        rate_limiter=rate_limiter,
                        conversation_guard=conversation_guard,
                        emit=emit,
                    )
                )
            return await anyio.to_thread.run_sync(
                partial(
                    execute_grounded_chat,
                    session_factory,
                    session_id=session_id,
                    payload=payload,
                    settings=settings,
                    embedding_provider=embedding_provider,
                    vector_store=vector_store,
                    bm25_cache=bm25_cache,
                    llm_provider=llm_provider,
                    rate_limiter=rate_limiter,
                    conversation_guard=conversation_guard,
                )
            )
        finally:
            semaphore.release()

    if request.headers.get("accept") != "application/x-ndjson":
        return await run_turn()

    # Only general model content deltas are exposed. Grounded answers remain withheld
    # until persisted and citation-verified. The worker retains its semaphore on disconnect.
    queue: asyncio.Queue[dict] = asyncio.Queue()
    loop = asyncio.get_running_loop()
    connected = True

    def emit(event: str, text: str) -> None:
        if connected:
            loop.call_soon_threadsafe(queue.put_nowait, {"type": event, "text": text})

    async def worker() -> None:
        try:
            answer = await run_turn(emit)
            await queue.put({"type": "result", "data": answer.model_dump(mode="json")})
        except AppError as exc:
            await queue.put(
                {
                    "type": "error",
                    "status": exc.status_code,
                    "error_code": exc.error_code,
                    "message": exc.message,
                    "retry_after": exc.headers.get("Retry-After"),
                }
            )
        except Exception:
            await queue.put(
                {
                    "type": "error",
                    "status": 500,
                    "error_code": "STREAM_FAILED",
                    "message": "Could not complete the response. Check your chat before retrying.",
                }
            )

    async def events():
        nonlocal connected
        task = asyncio.create_task(worker())
        try:
            yield json.dumps({"type": "status", "text": "Preparing your answer"}) + "\n"
            while True:
                try:
                    event = await asyncio.wait_for(queue.get(), timeout=5)
                except TimeoutError:
                    yield json.dumps({"type": "heartbeat"}) + "\n"
                    continue
                yield json.dumps(event, ensure_ascii=False) + "\n"
                if event["type"] in ("result", "error"):
                    break
        finally:
            connected = False
            # Do not duplicate calls or release budget early if the browser disconnects.
            # The bounded worker completes persistence and releases the semaphore itself.
            if task.done():
                await task

    return StreamingResponse(
        events(),
        media_type="application/x-ndjson",
        headers={"Cache-Control": "no-store", "X-Accel-Buffering": "no"},
    )
