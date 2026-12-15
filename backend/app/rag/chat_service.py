"""Grounded multi-turn chat orchestration with context budgeting, quota, and citation checks."""

import json
import re
from collections.abc import Sequence
from datetime import datetime
from uuid import UUID

from sqlalchemy import func, select
from sqlalchemy.orm import Session, sessionmaker

from backend.app.core.config import Settings
from backend.app.core.errors import (
    ConflictError,
    NotFoundError,
    RateLimitError,
    UnauthorizedError,
    UnprocessableEntityError,
)
from backend.app.core.rate_limit import SlidingWindowRateLimiter
from backend.app.core.security import ensure_utc
from backend.app.providers.embeddings import EmbeddingProvider
from backend.app.providers.llm import (
    LLMGenerationRequest,
    LLMGenerationResponse,
    LLMMessage,
    LLMProvider,
    LLMProviderError,
    get_model_capabilities,
)
from backend.app.rag.bm25 import SessionBM25Cache
from backend.app.rag.citation_verifier import (
    validate_structured_json,
    verify_citations_and_evidence,
)
from backend.app.rag.context_budget import BudgetedEvidenceItem, build_bounded_context
from backend.app.rag.prompting import (
    ANSWER_JSON_SCHEMA,
    SYSTEM_GROUNDING_PROMPT,
    build_grounded_messages,
    build_json_repair_messages,
)
from backend.app.rag.retrieval_service import execute_retrieval_search
from backend.app.schemas.conversations import (
    ChatAnswerSegment,
    ChatRequest,
    ChatResponse,
    VerifiedCitation,
)
from backend.app.storage.models import (
    ConversationMessageRecord,
    ConversationRecord,
    DocumentRecord,
    SessionRecord,
    utc_now,
)
from backend.app.storage.vector_store import QdrantVectorStore

_FOLLOWUP_TRIGGER_RE = re.compile(
    r"\b(it|its|they|them|their|that|this|those|these|above|previous|"
    r"advantage|advantages|disadvantage|disadvantages|difference|differ|compare)\b",
    re.IGNORECASE,
)


def parse_uuid_list(raw_json: str) -> list[UUID]:
    """Safely deserialize stored UUID JSON lists."""
    try:
        items = json.loads(raw_json)
        if not isinstance(items, list):
            return []
        return [UUID(str(item)) for item in items]
    except (ValueError, TypeError):
        return []


def dump_uuid_list(ids: Sequence[UUID]) -> str:
    """Serialize deduplicated UUID sequence cleanly as JSON."""
    unique = list(dict.fromkeys(ids))
    return json.dumps([str(item) for item in unique])


def scrub_deleted_document_from_conversations(
    db: Session,
    *,
    session_id: UUID,
    document_id: UUID,
    updated_at: datetime,
) -> None:
    """Remove deleted doc from conversation scopes and redact historical citation excerpts."""
    convs = list(
        db.scalars(select(ConversationRecord).where(ConversationRecord.session_id == session_id))
    )
    if not convs:
        return

    target_id_str = str(document_id)
    conv_ids = [c.id for c in convs]

    for conv in convs:
        scoped = parse_uuid_list(conv.selected_document_ids_json)
        if document_id in scoped:
            conv.selected_document_ids_json = dump_uuid_list(
                [doc_id for doc_id in scoped if doc_id != document_id]
            )
            conv.updated_at = updated_at

    msgs = list(
        db.scalars(
            select(ConversationMessageRecord).where(
                ConversationMessageRecord.conversation_id.in_(conv_ids)
            )
        )
    )
    for msg in msgs:
        msg_scope = parse_uuid_list(msg.selected_document_ids_json)
        if document_id in msg_scope:
            msg.selected_document_ids_json = dump_uuid_list(
                [doc_id for doc_id in msg_scope if doc_id != document_id]
            )
        try:
            cits = json.loads(msg.citations_json)
        except (ValueError, TypeError):
            continue
        if not isinstance(cits, list) or not cits:
            continue

        changed = False
        removed_excerpts: list[str] = []
        for cit in cits:
            if isinstance(cit, dict) and str(cit.get("document_id")) == target_id_str:
                old_excerpt = str(cit.get("excerpt") or "")
                if old_excerpt and old_excerpt != "[Source document deleted]":
                    removed_excerpts.append(old_excerpt)
                cit["excerpt"] = "[Source document deleted]"
                cit["source_deleted"] = True
                changed = True

        if changed:
            msg.citations_json = json.dumps(cits)
            for snippet in removed_excerpts:
                if snippet in msg.content:
                    msg.content = msg.content.replace(snippet, "[Deleted source excerpt]")
            if all(isinstance(c, dict) and bool(c.get("source_deleted")) for c in cits):
                msg.content = "[Response redacted because all cited source documents were deleted.]"


def _build_followup_retrieval_query(
    *,
    current_query: str,
    recent_history: Sequence[ConversationMessageRecord],
    max_query_chars: int,
) -> str:
    """Deterministically enrich ambiguous short follow-ups with the prior user turn."""
    cleaned = current_query.strip()
    words = cleaned.split()
    needs_context = len(words) <= 9 or bool(_FOLLOWUP_TRIGGER_RE.search(cleaned))
    if not needs_context:
        return cleaned

    prior_user_turns = [m.content.strip() for m in recent_history if m.role == "user"]
    if not prior_user_turns:
        return cleaned

    combined = f"{prior_user_turns[-1]} {cleaned}"
    return combined[:max_query_chars].strip()


def _validate_owned_document_ids(
    db: Session,
    *,
    session_id: UUID,
    document_ids: Sequence[UUID],
) -> list[DocumentRecord]:
    unique_ids = list(dict.fromkeys(document_ids))
    if not unique_ids:
        return []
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
    return docs


def _fallback_citations_from_evidence(
    evidence: Sequence[BudgetedEvidenceItem],
) -> list[VerifiedCitation]:
    return [
        VerifiedCitation(
            evidence_id=entry.evidence_id,
            chunk_id=entry.item.chunk_id,
            chunk_uid=entry.item.chunk_uid,
            document_id=entry.item.document_id,
            filename=entry.item.filename,
            page_number=entry.item.page_number,
            chunk_index=entry.item.chunk_index,
            char_start=entry.item.char_start,
            char_end=entry.item.char_end,
            excerpt=" ".join(entry.item.text.split())[:320],
            source_deleted=False,
        )
        for entry in evidence
    ]


def execute_grounded_chat(
    session_factory: sessionmaker[Session],
    *,
    session_id: UUID,
    payload: ChatRequest,
    settings: Settings,
    embedding_provider: EmbeddingProvider,
    vector_store: QdrantVectorStore,
    bm25_cache: SessionBM25Cache,
    llm_provider: LLMProvider,
    rate_limiter: SlidingWindowRateLimiter,
) -> ChatResponse:
    """Execute one authenticated, budget-checked, citation-verified grounded chat turn."""
    cleaned_query = payload.query.strip()
    if len(cleaned_query) > settings.max_chat_message_chars:
        raise UnprocessableEntityError(
            f"Query exceeds maximum length ({settings.max_chat_message_chars} chars).",
            error_code="QUERY_TOO_LONG",
        )

    # Consent gate before any external provider transmission
    if llm_provider.provider_name == "groq" and not payload.external_processing_consented:
        raise UnprocessableEntityError(
            "Explicit external processing consent is required before sending document excerpts "
            "to Groq.",
            error_code="EXTERNAL_PROCESSING_CONSENT_REQUIRED",
        )

    allowed_turn, retry_after = rate_limiter.check_and_record(
        f"chat_turn:{session_id}",
        limit=settings.llm_session_chat_turn_limit,
        window_seconds=settings.llm_rate_limit_window_seconds,
    )
    if not allowed_turn:
        raise RateLimitError(
            "Session chat turn quota reached. Please retry later.",
            retry_after_seconds=retry_after,
        )

    # Phase 1: Resolve/create conversation, lock conversation row, read history & doc scope
    with session_factory() as db:
        session_row = db.scalar(select(SessionRecord).where(SessionRecord.id == session_id))
        now = utc_now()
        if session_row is None or ensure_utc(session_row.expires_at) <= now:
            raise UnauthorizedError("Session is invalid or expired.")

        if payload.conversation_id is not None:
            conv = db.scalar(
                select(ConversationRecord)
                .where(
                    ConversationRecord.id == payload.conversation_id,
                    ConversationRecord.session_id == session_id,
                )
                .with_for_update()
            )
            if conv is None:
                raise NotFoundError("Conversation not found.", error_code="CONVERSATION_NOT_FOUND")
        else:
            conv_count = int(
                db.scalar(
                    select(func.count(ConversationRecord.id)).where(
                        ConversationRecord.session_id == session_id
                    )
                )
                or 0
            )
            if conv_count >= settings.max_conversations_per_session:
                raise UnprocessableEntityError(
                    f"Maximum limit of {settings.max_conversations_per_session} conversations "
                    "per session reached.",
                    error_code="CONVERSATION_QUOTA_EXCEEDED",
                )
            initial_scope = payload.document_ids or []
            if initial_scope:
                _validate_owned_document_ids(db, session_id=session_id, document_ids=initial_scope)
            conv = ConversationRecord(
                session_id=session_id,
                title=" ".join(cleaned_query.split())[:80] or "New Conversation",
                selected_document_ids_json=dump_uuid_list(initial_scope),
                message_count=0,
                created_at=now,
                updated_at=now,
            )
            db.add(conv)
            db.commit()
            db.refresh(conv)

        if conv.message_count + 2 > settings.max_messages_per_conversation:
            raise ConflictError(
                f"Conversation reached its {settings.max_messages_per_conversation}-message limit. "
                "Start a new conversation to continue.",
                error_code="CONVERSATION_MESSAGE_LIMIT_REACHED",
            )

        effective_doc_ids = (
            payload.document_ids
            if payload.document_ids is not None
            else (parse_uuid_list(conv.selected_document_ids_json) or None)
        )
        if effective_doc_ids is not None:
            _validate_owned_document_ids(db, session_id=session_id, document_ids=effective_doc_ids)

        recent_records = list(
            db.scalars(
                select(ConversationMessageRecord)
                .where(ConversationMessageRecord.conversation_id == conv.id)
                .order_by(ConversationMessageRecord.sequence_number.desc())
                .limit(settings.chat_history_max_messages * 2)
            )
        )
        recent_records.reverse()
        history_messages = [
            LLMMessage(role=m.role, content=m.content)  # type: ignore[arg-type]
            for m in recent_records
            if m.role in ("user", "assistant")
        ]
        retrieval_query = _build_followup_retrieval_query(
            current_query=cleaned_query,
            recent_history=recent_records,
            max_query_chars=settings.retrieval_max_query_chars,
        )
        conversation_id = conv.id

    # Phase 2: Execute retrieval (enforces ready status, session ownership, and PG revalidation)
    retrieval_resp = execute_retrieval_search(
        session_factory,
        session_id=session_id,
        query=retrieval_query,
        requested_document_ids=effective_doc_ids,
        retrieval_mode=payload.retrieval_mode,
        top_k=payload.top_k,
        settings=settings,
        embedding_provider=embedding_provider,
        vector_store=vector_store,
        bm25_cache=bm25_cache,
    )

    resolved_scope_ids = list(dict.fromkeys(item.document_id for item in retrieval_resp.results))
    if effective_doc_ids is not None:
        resolved_scope_ids = list(dict.fromkeys(effective_doc_ids))

    model_caps = get_model_capabilities(
        llm_provider.model_name,
        fallback_context_window=settings.chat_model_context_window,
    )
    effective_window = min(settings.chat_model_context_window, model_caps.context_window)

    budget_result = build_bounded_context(
        system_prompt=SYSTEM_GROUNDING_PROMPT,
        question=cleaned_query,
        history_messages=history_messages,
        retrieved_items=retrieval_resp.results,
        model_context_window=effective_window,
        max_output_tokens=settings.groq_max_output_tokens,
        safety_margin_tokens=settings.chat_prompt_safety_margin_tokens,
        max_evidence_tokens=settings.chat_evidence_max_tokens,
        max_history_messages=settings.chat_history_max_messages,
    )

    # Zero evidence hits -> safe insufficient_evidence without calling Groq
    if not budget_result.included_evidence:
        return _persist_and_return_turn(
            session_factory,
            session_id=session_id,
            conversation_id=conversation_id,
            user_query=cleaned_query,
            scope_doc_ids=resolved_scope_ids,
            answer_status="insufficient_evidence",
            answer_text=("No matching verified evidence chunks were retrieved for this question."),
            segments=[],
            citations=[],
            retrieval_mode=payload.retrieval_mode,
            retrieval_latency_ms=retrieval_resp.retrieval_latency_ms,
            generation_latency_ms=0.0,
            provider=llm_provider.provider_name,
            model=llm_provider.model_name,
            outbound_attempts=0,
            prompt_tokens=None,
            completion_tokens=None,
            total_tokens=None,
            consented=payload.external_processing_consented,
            fallback_used=False,
            error_code=None,
        )

    # Phase 3: Bounded LLM generation + JSON validation + retry accounting (zero refunds)
    prompt_messages = build_grounded_messages(
        question=cleaned_query,
        evidence=budget_result.included_evidence,
        history=budget_result.included_history,
    )

    outbound_attempts = 0
    total_prompt_tokens = 0
    total_completion_tokens = 0
    total_tokens = 0
    saw_token_usage = False
    total_gen_latency = 0.0
    max_attempts = 1 + settings.groq_max_retries
    structured_answer = None
    last_error: LLMProviderError | None = None
    last_schema_error: str | None = None
    active_messages = prompt_messages
    effective_model_name = llm_provider.model_name

    while outbound_attempts < max_attempts:
        allowed_global, global_retry_after = rate_limiter.check_and_record(
            "outbound_llm:global",
            limit=settings.llm_server_outbound_limit,
            window_seconds=settings.llm_rate_limit_window_seconds,
        )
        if not allowed_global:
            last_error = RateLimitError(  # type: ignore[assignment]
                "Server outbound LLM request budget exhausted. Please retry shortly.",
                retry_after_seconds=global_retry_after,
            )
            if payload.allow_retrieval_fallback:
                break
            raise last_error

        outbound_attempts += 1
        try:
            gen_resp: LLMGenerationResponse = llm_provider.generate(
                LLMGenerationRequest(
                    messages=active_messages,
                    response_schema_name="grounded_rag_answer",
                    response_json_schema=ANSWER_JSON_SCHEMA,
                    temperature=settings.groq_temperature,
                    max_tokens=settings.groq_max_output_tokens,
                )
            )
        except LLMProviderError as exc:
            last_error = exc
            if exc.retryable and outbound_attempts < max_attempts:
                continue
            break

        effective_model_name = gen_resp.model
        total_gen_latency += gen_resp.latency_ms
        if gen_resp.prompt_tokens is not None:
            total_prompt_tokens += gen_resp.prompt_tokens
            saw_token_usage = True
        if gen_resp.completion_tokens is not None:
            total_completion_tokens += gen_resp.completion_tokens
            saw_token_usage = True
        if gen_resp.total_tokens is not None:
            total_tokens += gen_resp.total_tokens
            saw_token_usage = True

        parsed_obj, schema_err = validate_structured_json(gen_resp.raw_text)
        if parsed_obj is not None:
            structured_answer = parsed_obj
            last_schema_error = None
            break

        last_schema_error = schema_err
        if outbound_attempts < max_attempts:
            active_messages = build_json_repair_messages(
                prior_messages=prompt_messages,
                invalid_output_summary=schema_err or "invalid JSON",
            )

    # Handle provider outage / budget limit / malformed output safely
    if structured_answer is None:
        if last_error is not None:
            if not payload.allow_retrieval_fallback:
                if isinstance(last_error, RateLimitError):
                    raise last_error
                _persist_and_return_turn(
                    session_factory,
                    session_id=session_id,
                    conversation_id=conversation_id,
                    user_query=cleaned_query,
                    scope_doc_ids=resolved_scope_ids,
                    answer_status="provider_error",
                    answer_text="Answer generation failed because the LLM provider is unavailable.",
                    segments=[],
                    citations=[],
                    retrieval_mode=payload.retrieval_mode,
                    retrieval_latency_ms=retrieval_resp.retrieval_latency_ms,
                    generation_latency_ms=round(total_gen_latency, 2),
                    provider=llm_provider.provider_name,
                    model=effective_model_name,
                    outbound_attempts=outbound_attempts,
                    prompt_tokens=total_prompt_tokens if saw_token_usage else None,
                    completion_tokens=total_completion_tokens if saw_token_usage else None,
                    total_tokens=total_tokens if saw_token_usage else None,
                    consented=payload.external_processing_consented,
                    fallback_used=False,
                    error_code=last_error.error_code,
                )
                raise last_error

            fallback_cits = _fallback_citations_from_evidence(budget_result.included_evidence)
            return _persist_and_return_turn(
                session_factory,
                session_id=session_id,
                conversation_id=conversation_id,
                user_query=cleaned_query,
                scope_doc_ids=resolved_scope_ids,
                answer_status="retrieval_only_fallback",
                answer_text=(
                    "Answer synthesis is temporarily unavailable; displaying verified source "
                    "excerpts retrieved directly from your indexed documents."
                ),
                segments=[],
                citations=fallback_cits,
                retrieval_mode=payload.retrieval_mode,
                retrieval_latency_ms=retrieval_resp.retrieval_latency_ms,
                generation_latency_ms=round(total_gen_latency, 2),
                provider=llm_provider.provider_name,
                model=effective_model_name,
                outbound_attempts=outbound_attempts,
                prompt_tokens=total_prompt_tokens if saw_token_usage else None,
                completion_tokens=total_completion_tokens if saw_token_usage else None,
                total_tokens=total_tokens if saw_token_usage else None,
                consented=payload.external_processing_consented,
                fallback_used=True,
                error_code=last_error.error_code,
            )

        return _persist_and_return_turn(
            session_factory,
            session_id=session_id,
            conversation_id=conversation_id,
            user_query=cleaned_query,
            scope_doc_ids=resolved_scope_ids,
            answer_status="insufficient_evidence",
            answer_text=(
                "Model output did not satisfy grounded schema validation; refusing unverified "
                "response."
            ),
            segments=[],
            citations=[],
            retrieval_mode=payload.retrieval_mode,
            retrieval_latency_ms=retrieval_resp.retrieval_latency_ms,
            generation_latency_ms=round(total_gen_latency, 2),
            provider=llm_provider.provider_name,
            model=effective_model_name,
            outbound_attempts=outbound_attempts,
            prompt_tokens=total_prompt_tokens if saw_token_usage else None,
            completion_tokens=total_completion_tokens if saw_token_usage else None,
            total_tokens=total_tokens if saw_token_usage else None,
            consented=payload.external_processing_consented,
            fallback_used=False,
            error_code=last_schema_error or "INVALID_MODEL_OUTPUT",
        )

    # Phase 4: Verify citations, quotes, session expiry, and PG ownership before persisting
    with session_factory() as db:
        verification = verify_citations_and_evidence(
            db,
            structured=structured_answer,
            supplied_evidence=budget_result.included_evidence,
            session_id=session_id,
            expected_embedding_model=embedding_provider.model_name,
            expected_embedding_version=embedding_provider.model_version,
        )

    return _persist_and_return_turn(
        session_factory,
        session_id=session_id,
        conversation_id=conversation_id,
        user_query=cleaned_query,
        scope_doc_ids=resolved_scope_ids,
        answer_status=verification.answer_status,
        answer_text=verification.answer_text,
        segments=verification.segments,
        citations=verification.citations,
        retrieval_mode=payload.retrieval_mode,
        retrieval_latency_ms=retrieval_resp.retrieval_latency_ms,
        generation_latency_ms=round(total_gen_latency, 2),
        provider=llm_provider.provider_name,
        model=effective_model_name,
        outbound_attempts=outbound_attempts,
        prompt_tokens=total_prompt_tokens if saw_token_usage else None,
        completion_tokens=total_completion_tokens if saw_token_usage else None,
        total_tokens=total_tokens if saw_token_usage else None,
        consented=payload.external_processing_consented,
        fallback_used=False,
        error_code=verification.failure_reason,
    )


def _persist_and_return_turn(
    session_factory: sessionmaker[Session],
    *,
    session_id: UUID,
    conversation_id: UUID,
    user_query: str,
    scope_doc_ids: Sequence[UUID],
    answer_status: str,
    answer_text: str,
    segments: list[ChatAnswerSegment],
    citations: list[VerifiedCitation],
    retrieval_mode: str,
    retrieval_latency_ms: float,
    generation_latency_ms: float,
    provider: str,
    model: str,
    outbound_attempts: int,
    prompt_tokens: int | None,
    completion_tokens: int | None,
    total_tokens: int | None,
    consented: bool,
    fallback_used: bool,
    error_code: str | None,
) -> ChatResponse:
    with session_factory() as db:
        session_row = db.scalar(
            select(SessionRecord).where(SessionRecord.id == session_id).with_for_update()
        )
        now = utc_now()
        if session_row is None or ensure_utc(session_row.expires_at) <= now:
            raise UnauthorizedError("Session expired before conversation turn completed.")

        conv = db.scalar(
            select(ConversationRecord)
            .where(
                ConversationRecord.id == conversation_id,
                ConversationRecord.session_id == session_id,
            )
            .with_for_update()
        )
        if conv is None:
            raise NotFoundError(
                "Conversation was deleted before completion.",
                error_code="CONVERSATION_NOT_FOUND",
            )

        next_seq = conv.message_count + 1
        scope_json = dump_uuid_list(scope_doc_ids)
        cits_json = json.dumps([cit.model_dump(mode="json") for cit in citations])

        user_msg = ConversationMessageRecord(
            conversation_id=conv.id,
            sequence_number=next_seq,
            role="user",
            content=user_query,
            selected_document_ids_json=scope_json,
            answer_status="user_prompt",
            citations_json="[]",
            outbound_attempts=0,
            external_processing_consented=consented,
            created_at=now,
        )
        assistant_msg = ConversationMessageRecord(
            conversation_id=conv.id,
            sequence_number=next_seq + 1,
            role="assistant",
            content=answer_text,
            selected_document_ids_json=scope_json,
            answer_status=answer_status,
            citations_json=cits_json,
            retrieval_mode=retrieval_mode,
            provider=provider,
            model=model,
            outbound_attempts=outbound_attempts,
            prompt_tokens=prompt_tokens,
            completion_tokens=completion_tokens,
            total_tokens=total_tokens,
            retrieval_latency_ms=retrieval_latency_ms,
            generation_latency_ms=generation_latency_ms,
            external_processing_consented=consented,
            error_code=error_code,
            created_at=now,
        )
        db.add(user_msg)
        db.add(assistant_msg)
        conv.message_count = next_seq + 1
        conv.updated_at = now
        if not parse_uuid_list(conv.selected_document_ids_json) and scope_doc_ids:
            conv.selected_document_ids_json = scope_json
        db.commit()
        db.refresh(user_msg)
        db.refresh(assistant_msg)

        return ChatResponse(
            conversation_id=conv.id,
            user_message_id=user_msg.id,
            message_id=assistant_msg.id,
            answer_status=answer_status,  # type: ignore[arg-type]
            answer_text=answer_text,
            segments=segments,
            citations=citations,
            retrieval_mode=retrieval_mode,  # type: ignore[arg-type]
            retrieval_latency_ms=retrieval_latency_ms,
            generation_latency_ms=generation_latency_ms,
            provider=provider,
            model=model,
            outbound_attempts=outbound_attempts,
            prompt_tokens=prompt_tokens,
            completion_tokens=completion_tokens,
            total_tokens=total_tokens,
            fallback_used=fallback_used,
            error_code=error_code,
        )
