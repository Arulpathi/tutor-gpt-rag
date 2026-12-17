"""Grounded multi-turn chat orchestration with context budgeting, quota, and citation checks."""

import json
import re
import threading
from collections.abc import Sequence
from datetime import datetime
from uuid import UUID

from sqlalchemy import func, select
from sqlalchemy.orm import Session, sessionmaker

from backend.app.core.config import Settings, resolve_session_limits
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
    ProviderStructuredOutputError,
    get_model_capabilities,
)
from backend.app.rag.bm25 import SessionBM25Cache
from backend.app.rag.citation_verifier import (
    validate_structured_json,
    verify_citations_and_evidence,
)
from backend.app.rag.context_budget import (
    BudgetedEvidenceItem,
    build_bounded_context,
    validate_serialized_prompt_budget,
)
from backend.app.rag.prompting import (
    ANSWER_JSON_SCHEMA,
    SYSTEM_GROUNDING_PROMPT,
    build_citation_repair_messages,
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
from backend.app.storage.budgets import consume_persistent_llm_budgets_in_tx
from backend.app.storage.models import (
    ConversationMessageRecord,
    ConversationRecord,
    DocumentChunkRecord,
    DocumentRecord,
    SessionRecord,
    utc_now,
)
from backend.app.storage.vector_store import VectorStore

_FOLLOWUP_TRIGGER_RE = re.compile(
    r"\b(it|its|they|them|their|that|this|those|these|above|previous|"
    r"advantage|advantages|disadvantage|disadvantages|difference|differ|compare|example|examples)\b",
    re.IGNORECASE,
)
_FORMAT_ONLY_RE = re.compile(
    r"^(?:please\s+)?(?:in\s+\d+\s+(?:lines?|words?|sentences?|points?|paragraphs?)|"
    r"(?:make\s+it\s+)?(?:shorter|longer|simpler)|explain more simply|give an example|"
    r"summarize in \d+ points|expand(?:\s+(?:it|that))?|"
    r"(?:explain|summarize)\s+(?:it|that|this)(?:\s+further)?|(?:translate|explain|answer)\s+(?:it\s+)?in\s+(?:tamil|english|hindi))\s*[.!?]*$",
    re.IGNORECASE,
)
_GREETING_RE = re.compile(
    r"(?:hi|hey|hello|good\s+(?:morning|afternoon|evening)|thanks|thank\s+you|"
    r"namaste|namaskar|vanakkam|vanakam|nandri|நன்றி|धन्यवाद|dhanyavad|வணக்கம்|नमस्ते)[!.?🙏 ]*",
    re.IGNORECASE,
)
_REPAIRABLE_CITATION_FAILURES = frozenset(
    {
        "EMPTY_SEGMENTS_IN_ANSWERED_STATUS",
        "MISSING_SEGMENT_CITATIONS",
        "UNKNOWN_EVIDENCE_ID",
        "QUOTE_MISMATCH",
    }
)
_REDACTED_RESPONSE_TEXT = "[Response redacted because a cited source document was deleted.]"
_REDACTED_ERROR_CODE = "SOURCE_DELETED_REDACTED"


class ConversationTurnGuard:
    """Process-local non-blocking per-conversation mutex preventing overlapping local turns."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._active: set[UUID] = set()

    def try_acquire(self, conversation_id: UUID) -> bool:
        """Reserve conversation slot if not already running a turn in this process."""
        with self._lock:
            if conversation_id in self._active:
                return False
            self._active.add(conversation_id)
            return True

    def release(self, conversation_id: UUID) -> None:
        """Release reserved conversation turn slot."""
        with self._lock:
            self._active.discard(conversation_id)


def _is_assistant_message_redacted(msg: ConversationMessageRecord) -> bool:
    """Return True if an assistant message had any cited source deleted/redacted."""
    if msg.role != "assistant":
        return False
    if msg.error_code == _REDACTED_ERROR_CODE or msg.content == _REDACTED_RESPONSE_TEXT:
        return True
    try:
        cits = json.loads(msg.citations_json)
    except Exception:
        return False
    return any(isinstance(c, dict) and bool(c.get("source_deleted")) for c in cits)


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
            for cit in cits:
                if isinstance(cit, dict) and not cit.get("source_deleted"):
                    cit["excerpt"] = "[Excerpt removed with redacted response]"
            msg.citations_json = json.dumps(cits)
            # Conservatively redact the entire assistant turn whenever ANY cited source is
            # deleted so multi-source paraphrased claims never persist after deletion.
            msg.content = _REDACTED_RESPONSE_TEXT
            msg.error_code = _REDACTED_ERROR_CODE


def _build_followup_retrieval_query(
    *,
    current_query: str,
    recent_history: Sequence[ConversationMessageRecord],
    max_query_chars: int,
) -> str:
    """Deterministically enrich ambiguous short follow-ups with the prior user turn."""
    cleaned = current_query.strip()
    words = cleaned.split()
    needs_context = (
        bool(_FOLLOWUP_TRIGGER_RE.search(cleaned))
        or bool(_FORMAT_ONLY_RE.fullmatch(cleaned))
        or (
            len(words) <= 3
            and cleaned.lower().rstrip("?.!")
            in {
                "why",
                "how",
                "examples",
                "more examples",
                "give examples",
                "tell me more",
                "continue",
            }
        )
    )
    if not needs_context:
        return cleaned

    prior_user_turns = [m.content.strip() for m in recent_history if m.role == "user"]
    if not prior_user_turns:
        return cleaned

    # Consecutive format-only requests (e.g. 'in 5 lines', then 'in 10 lines')
    # should continue retrieving the subject rather than only searching for formatting words.
    prior_topic = next(
        (turn for turn in reversed(prior_user_turns) if not _FORMAT_ONLY_RE.fullmatch(turn)),
        prior_user_turns[-1],
    )
    if _FORMAT_ONLY_RE.fullmatch(cleaned) and not _FORMAT_ONLY_RE.fullmatch(prior_topic):
        return prior_topic[:max_query_chars].strip()
    combined = f"{prior_topic} {cleaned}"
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


def _revalidate_turn_authorization(
    db: Session,
    *,
    session_id: UUID,
    conversation_id: UUID,
    expected_doc_ids: Sequence[UUID],
    evidence_items: Sequence[BudgetedEvidenceItem],
    expected_embedding_model: str,
    expected_embedding_version: str,
) -> None:
    """Verify session expiry, conversation ownership, doc readiness, and chunk existence."""
    now = utc_now()
    session_row = db.scalar(select(SessionRecord).where(SessionRecord.id == session_id))
    if session_row is None or ensure_utc(session_row.expires_at) <= now:
        raise UnauthorizedError("Session expired or invalid before generation step.")

    conv = db.scalar(
        select(ConversationRecord).where(
            ConversationRecord.id == conversation_id,
            ConversationRecord.session_id == session_id,
        )
    )
    if conv is None:
        raise NotFoundError(
            "Conversation was deleted before completion.",
            error_code="CONVERSATION_NOT_FOUND",
        )

    if expected_doc_ids:
        ready_doc_ids = set(
            db.scalars(
                select(DocumentRecord.id).where(
                    DocumentRecord.session_id == session_id,
                    DocumentRecord.id.in_(expected_doc_ids),
                    DocumentRecord.status == "ready",
                )
            )
        )
        if len(ready_doc_ids) != len(set(expected_doc_ids)):
            raise ConflictError(
                "One or more selected source documents were deleted or are no longer ready.",
                error_code="SOURCE_DELETED_DURING_GENERATION",
            )

    if evidence_items:
        chunk_ids = list({entry.item.chunk_id for entry in evidence_items})
        valid_chunk_ids = set(
            db.scalars(
                select(DocumentChunkRecord.id)
                .join(DocumentRecord, DocumentChunkRecord.document_id == DocumentRecord.id)
                .where(
                    DocumentRecord.session_id == session_id,
                    DocumentRecord.status == "ready",
                    DocumentRecord.embedding_model == expected_embedding_model,
                    DocumentRecord.embedding_version == expected_embedding_version,
                    DocumentChunkRecord.id.in_(chunk_ids),
                )
            )
        )
        if len(valid_chunk_ids) != len(chunk_ids):
            raise ConflictError(
                "Retrieved source evidence was deleted or invalidated during generation.",
                error_code="SOURCE_DELETED_DURING_GENERATION",
            )


def execute_grounded_chat(
    session_factory: sessionmaker[Session],
    *,
    session_id: UUID,
    payload: ChatRequest,
    settings: Settings,
    embedding_provider: EmbeddingProvider,
    vector_store: VectorStore,
    bm25_cache: SessionBM25Cache,
    llm_provider: LLMProvider,
    rate_limiter: SlidingWindowRateLimiter,
    conversation_guard: ConversationTurnGuard | None = None,
) -> ChatResponse:
    """Execute one authenticated, budget-checked, citation-verified grounded chat turn."""
    cleaned_query = payload.query.strip()
    if len(cleaned_query) > settings.max_chat_message_chars:
        raise UnprocessableEntityError(
            f"Query exceeds maximum length ({settings.max_chat_message_chars} chars).",
            error_code="QUERY_TOO_LONG",
        )

    # Standalone greetings are not document questions. Never spend retrieval, consent,
    # or AI budget on them, including for direct API clients.
    if _GREETING_RE.fullmatch(cleaned_query):
        raise UnprocessableEntityError(
            "Hello! Ask a question about your PDFs to get a cited answer. No AI question was used.",
            error_code="NON_DOCUMENT_GREETING",
        )

    # Consent gate before any external provider transmission
    is_external_provider = bool(
        getattr(llm_provider, "is_external", llm_provider.provider_name == "groq")
    )
    if is_external_provider and not payload.external_processing_consented:
        raise UnprocessableEntityError(
            "Explicit external processing consent is required before sending document excerpts "
            "to Groq.",
            error_code="EXTERNAL_PROCESSING_CONSENT_REQUIRED",
        )

    guarded_conv_id: UUID | None = None
    if payload.conversation_id is not None and conversation_guard is not None:
        if not conversation_guard.try_acquire(payload.conversation_id):
            raise ConflictError(
                "Another chat turn is already in progress for this conversation. "
                "Wait for it to finish before sending the next message.",
                error_code="CONVERSATION_TURN_IN_PROGRESS",
            )
        guarded_conv_id = payload.conversation_id

    try:
        return _execute_grounded_chat_locked(
            session_factory,
            session_id=session_id,
            payload=payload,
            cleaned_query=cleaned_query,
            is_external_provider=is_external_provider,
            settings=settings,
            embedding_provider=embedding_provider,
            vector_store=vector_store,
            bm25_cache=bm25_cache,
            llm_provider=llm_provider,
            rate_limiter=rate_limiter,
        )
    finally:
        if guarded_conv_id is not None and conversation_guard is not None:
            conversation_guard.release(guarded_conv_id)


def _execute_grounded_chat_locked(
    session_factory: sessionmaker[Session],
    *,
    session_id: UUID,
    payload: ChatRequest,
    cleaned_query: str,
    is_external_provider: bool,
    settings: Settings,
    embedding_provider: EmbeddingProvider,
    vector_store: VectorStore,
    bm25_cache: SessionBM25Cache,
    llm_provider: LLMProvider,
    rate_limiter: SlidingWindowRateLimiter,
) -> ChatResponse:
    # Phase 1: Lock SessionRecord -> ConversationRecord atomically, check quotas, read history
    with session_factory() as db:
        session_row = db.scalar(
            select(SessionRecord).where(SessionRecord.id == session_id).with_for_update()
        )
        now = utc_now()
        if session_row is None or ensure_utc(session_row.expires_at) <= now:
            raise UnauthorizedError("Session is invalid or expired.")

        effective_limits = resolve_session_limits(settings, session_row.mode)
        if session_row.ai_questions_used >= effective_limits.max_ai_questions:
            remaining_ttl = max(
                1, int((ensure_utc(session_row.expires_at) - now).total_seconds()) + 1
            )
            raise RateLimitError(
                f"Session AI question limit ({effective_limits.max_ai_questions}) reached. "
                "Use Retrieval-Only Excerpts or reset your session to start fresh.",
                retry_after_seconds=remaining_ttl,
            )

        allowed_turn, retry_after = rate_limiter.check_and_record(
            f"chat_turn:{session_id}",
            limit=effective_limits.max_ai_questions,
            window_seconds=settings.llm_rate_limit_window_seconds,
        )
        if not allowed_turn:
            raise RateLimitError(
                "Session chat turn quota reached. Please retry later.",
                retry_after_seconds=retry_after,
            )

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

        if conv.chat_mode != "documents":
            raise ConflictError(
                "Start a document chat to ask about PDFs.", error_code="CHAT_MODE_MISMATCH"
            )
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
        # Exclude redacted assistant responses from future generation & follow-up context.
        safe_recent_records = [m for m in recent_records if not _is_assistant_message_redacted(m)]
        history_messages = [
            LLMMessage(role=m.role, content=m.content)  # type: ignore[arg-type]
            for m in safe_recent_records
            if m.role in ("user", "assistant")
        ]
        retrieval_query = _build_followup_retrieval_query(
            current_query=cleaned_query,
            recent_history=safe_recent_records,
            max_query_chars=settings.retrieval_max_query_chars,
        )
        conversation_id = conv.id

    generation_question = cleaned_query
    if _FORMAT_ONLY_RE.fullmatch(cleaned_query) and retrieval_query != cleaned_query:
        generation_question = f"Previous topic: {retrieval_query}\nCurrent request: {cleaned_query}"
    language = {"en": "English", "ta": "Tamil", "hi": "Hindi"}.get(payload.answer_language)
    if not language:
        if re.search(r"[஀-௿]", cleaned_query):
            language = "Tamil"
        elif re.search(r"[ऀ-ॿ]", cleaned_query):
            language = "Hindi"
    if language:
        generation_question += (
            f"\nRespond in {language}; keep source quotes verbatim in their original language."
        )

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
        question=generation_question,
        history_messages=history_messages,
        retrieved_items=retrieval_resp.results,
        model_context_window=effective_window,
        max_output_tokens=settings.groq_max_output_tokens,
        safety_margin_tokens=settings.chat_prompt_safety_margin_tokens,
        max_evidence_tokens=settings.chat_evidence_max_tokens,
        max_history_messages=settings.chat_history_max_messages,
        response_json_schema=ANSWER_JSON_SCHEMA,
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
            provider_invocations=0,
            external_http_attempts=0,
            fake_invocations=0,
            retry_attempts=0,
            repair_attempts=0,
            prompt_tokens=None,
            completion_tokens=None,
            total_tokens=None,
            consented=payload.external_processing_consented,
            fallback_used=False,
            error_code=None,
            max_messages_per_conversation=settings.max_messages_per_conversation,
            expected_embedding_model=embedding_provider.model_name,
            expected_embedding_version=embedding_provider.model_version,
        )

    # Phase 3: Bounded LLM generation + JSON validation + pre-attempt authorization & budgets
    prompt_messages = build_grounded_messages(
        question=generation_question,
        evidence=budget_result.included_evidence,
        history=budget_result.included_history,
    )

    script = {"Tamil": r"[அ-ஹ]", "Hindi": r"[अ-ह]"}.get(language)
    if language:
        instruction = {
            "Tamil": "அனைத்து விளக்கங்களையும் தமிழில் எழுதுங்கள். Use Tamil script for claims.",
            "Hindi": "सभी दावे हिन्दी में लिखें। Use Devanagari for claims.",
            "English": "Write all claims in English.",
        }[language]
        prompt_messages = list(prompt_messages)
        prompt_messages[0] = LLMMessage(
            role="system",
            content=SYSTEM_GROUNDING_PROMPT
            + "\nREQUIRED OUTPUT LANGUAGE: "
            + instruction
            + " Only citations.quote must remain verbatim in the source language. "
            "Copy a short continuous phrase directly from each cited block before "
            "writing the translated claim. Never translate the quote or join fragments. "
            "Keep JSON keys and status in English.",
        )

    provider_invocations = 0
    external_http_attempts = 0
    fake_invocations = 0
    retry_attempts = 0
    repair_attempts = 0
    total_prompt_tokens = 0
    total_completion_tokens = 0
    total_tokens = 0
    saw_token_usage = False
    total_gen_latency = 0.0
    max_attempts = 1 + settings.groq_max_retries
    structured_answer = None
    verification = None
    last_error: LLMProviderError | RateLimitError | None = None
    last_schema_error: str | None = None
    active_messages = prompt_messages
    effective_model_name = llm_provider.model_name
    attempt_is_retry = False
    attempt_is_repair = False
    session_question_counted = False
    prefer_json_object = False

    while provider_invocations < max_attempts:
        validate_serialized_prompt_budget(
            active_messages,
            response_json_schema=ANSWER_JSON_SCHEMA,
            model_context_window=effective_window,
            max_output_tokens=settings.groq_max_output_tokens,
            safety_margin_tokens=settings.chat_prompt_safety_margin_tokens,
        )

        with session_factory() as db:
            locked_session = db.scalar(
                select(SessionRecord).where(SessionRecord.id == session_id).with_for_update()
            )
            now = utc_now()
            if locked_session is None or ensure_utc(locked_session.expires_at) <= now:
                raise UnauthorizedError("Session expired or invalid before generation step.")
            _revalidate_turn_authorization(
                db,
                session_id=session_id,
                conversation_id=conversation_id,
                expected_doc_ids=resolved_scope_ids,
                evidence_items=budget_result.included_evidence,
                expected_embedding_model=embedding_provider.model_name,
                expected_embedding_version=embedding_provider.model_version,
            )
            if not session_question_counted:
                if locked_session.ai_questions_used >= effective_limits.max_ai_questions:
                    remaining_ttl = max(
                        1, int((ensure_utc(locked_session.expires_at) - now).total_seconds()) + 1
                    )
                    raise RateLimitError(
                        f"Session AI question limit ({effective_limits.max_ai_questions}) reached.",
                        retry_after_seconds=remaining_ttl,
                    )
            if is_external_provider:
                allowed_global, global_retry_after = rate_limiter.check_and_record(
                    "outbound_llm:global",
                    limit=settings.llm_server_outbound_limit,
                    window_seconds=settings.llm_rate_limit_window_seconds,
                )
                if not allowed_global:
                    last_error = RateLimitError(
                        "Server outbound LLM request budget exhausted. Please retry shortly.",
                        retry_after_seconds=global_retry_after,
                    )
                    if payload.allow_retrieval_fallback:
                        break
                    raise last_error
                try:
                    consume_persistent_llm_budgets_in_tx(db, settings)
                except RateLimitError as budget_exc:
                    last_error = budget_exc
                    if payload.allow_retrieval_fallback:
                        break
                    raise
            # Commit all shared counters and the first per-session question
            # together, before transmission. A budget denial costs no question.
            if not session_question_counted:
                locked_session.ai_questions_used += 1
                session_question_counted = True
            db.commit()

        if is_external_provider:
            external_http_attempts += 1
        else:
            fake_invocations += 1

        provider_invocations += 1
        if attempt_is_retry:
            retry_attempts += 1
        if attempt_is_repair:
            repair_attempts += 1
        attempt_is_retry = False
        attempt_is_repair = False

        try:
            gen_resp: LLMGenerationResponse = llm_provider.generate(
                LLMGenerationRequest(
                    messages=active_messages,
                    response_schema_name="grounded_rag_answer",
                    response_json_schema=ANSWER_JSON_SCHEMA,
                    temperature=settings.groq_temperature,
                    max_tokens=settings.groq_max_output_tokens,
                    prefer_json_object=prefer_json_object,
                )
            )
        except LLMProviderError as exc:
            last_error = exc
            if exc.retryable and provider_invocations < max_attempts:
                if isinstance(exc, ProviderStructuredOutputError):
                    if prefer_json_object:
                        break
                    prefer_json_object = True
                attempt_is_retry = True
                continue
            break

        last_error = None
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
            with session_factory() as db:
                candidate_verification = verify_citations_and_evidence(
                    db,
                    structured=parsed_obj,
                    supplied_evidence=budget_result.included_evidence,
                    session_id=session_id,
                    expected_embedding_model=embedding_provider.model_name,
                    expected_embedding_version=embedding_provider.model_version,
                )
            if (
                script
                and candidate_verification.answer_status == "answered"
                and not re.search(script, candidate_verification.answer_text)
            ):
                last_schema_error = "ANSWER_LANGUAGE_MISMATCH"
                if provider_invocations < max_attempts:
                    active_messages = [
                        *prompt_messages,
                        LLMMessage(
                            role="user",
                            content=f"Rewrite claims in {language} script. "
                            "Preserve exact source quotes and the same JSON schema.",
                        ),
                    ]
                    attempt_is_repair = True
                continue
            failure = candidate_verification.failure_reason
            if (
                failure is not None
                and failure in _REPAIRABLE_CITATION_FAILURES
                and provider_invocations < max_attempts
            ):
                repair_messages = build_citation_repair_messages(
                    prior_messages=prompt_messages, failure_reason=failure
                )
                try:
                    validate_serialized_prompt_budget(
                        repair_messages,
                        response_json_schema=ANSWER_JSON_SCHEMA,
                        model_context_window=effective_window,
                        max_output_tokens=settings.groq_max_output_tokens,
                        safety_margin_tokens=settings.chat_prompt_safety_margin_tokens,
                    )
                except UnprocessableEntityError:
                    # The repair cannot fit. Keep the original safe refusal.
                    pass
                else:
                    active_messages = repair_messages
                    attempt_is_repair = True
                    continue
            if script and failure == "QUOTE_MISMATCH" and payload.allow_retrieval_fallback:
                # Discard the entire unverified response. Use only authorized excerpts.
                last_schema_error = failure
                break
            structured_answer = parsed_obj
            verification = candidate_verification
            last_schema_error = None
            break

        last_schema_error = schema_err
        if provider_invocations < max_attempts:
            attempt_is_repair = True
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
                    provider_invocations=provider_invocations,
                    external_http_attempts=external_http_attempts,
                    fake_invocations=fake_invocations,
                    retry_attempts=retry_attempts,
                    repair_attempts=repair_attempts,
                    prompt_tokens=total_prompt_tokens if saw_token_usage else None,
                    completion_tokens=total_completion_tokens if saw_token_usage else None,
                    total_tokens=total_tokens if saw_token_usage else None,
                    consented=payload.external_processing_consented,
                    fallback_used=False,
                    error_code=last_error.error_code,
                    max_messages_per_conversation=settings.max_messages_per_conversation,
                    expected_embedding_model=embedding_provider.model_name,
                    expected_embedding_version=embedding_provider.model_version,
                )
                raise last_error

            with session_factory() as db:
                _revalidate_turn_authorization(
                    db,
                    session_id=session_id,
                    conversation_id=conversation_id,
                    expected_doc_ids=resolved_scope_ids,
                    evidence_items=budget_result.included_evidence,
                    expected_embedding_model=embedding_provider.model_name,
                    expected_embedding_version=embedding_provider.model_version,
                )

            delay = (
                int(last_error.headers.get("Retry-After", "60"))
                if isinstance(last_error, RateLimitError)
                else 60
            )
            fallback_cits = _fallback_citations_from_evidence(budget_result.included_evidence)
            return _persist_and_return_turn(
                session_factory,
                session_id=session_id,
                conversation_id=conversation_id,
                user_query=cleaned_query,
                scope_doc_ids=resolved_scope_ids,
                answer_status="retrieval_only_fallback",
                answer_text=(
                    (
                        "Shared AI allowance reached. Try again in about "
                        f"{max(1, (delay + 59) // 60)} min. "
                        if isinstance(last_error, RateLimitError)
                        else "The AI provider is rate limiting requests. Try again later. "
                        if last_error.error_code == "LLM_PROVIDER_RATE_LIMITED"
                        else "AI answer synthesis is temporarily unavailable. "
                    )
                    + "Displaying verified source excerpts from your indexed documents."
                ),
                segments=[],
                citations=fallback_cits,
                retrieval_mode=payload.retrieval_mode,
                retrieval_latency_ms=retrieval_resp.retrieval_latency_ms,
                generation_latency_ms=round(total_gen_latency, 2),
                provider=llm_provider.provider_name,
                model=effective_model_name,
                provider_invocations=provider_invocations,
                external_http_attempts=external_http_attempts,
                fake_invocations=fake_invocations,
                retry_attempts=retry_attempts,
                repair_attempts=repair_attempts,
                prompt_tokens=total_prompt_tokens if saw_token_usage else None,
                completion_tokens=total_completion_tokens if saw_token_usage else None,
                total_tokens=total_tokens if saw_token_usage else None,
                consented=payload.external_processing_consented,
                fallback_used=True,
                error_code=last_error.error_code,
                max_messages_per_conversation=settings.max_messages_per_conversation,
                expected_embedding_model=embedding_provider.model_name,
                expected_embedding_version=embedding_provider.model_version,
            )

        return _persist_and_return_turn(
            session_factory,
            session_id=session_id,
            conversation_id=conversation_id,
            user_query=cleaned_query,
            scope_doc_ids=resolved_scope_ids,
            answer_status="retrieval_only_fallback"
            if payload.allow_retrieval_fallback
            else "provider_error",
            answer_text=(
                "தமிழில் பதிலை உருவாக்க முடியவில்லை. மூல ஆவணத்தின் பகுதிகள் கீழே உள்ளன."
                if payload.allow_retrieval_fallback and language == "Tamil"
                else "हिन्दी में उत्तर नहीं बन सका। नीचे मूल दस्तावेज़ के अंश हैं।"
                if payload.allow_retrieval_fallback and language == "Hindi"
                else "I couldn't verify the generated answer. Here are passages from your PDFs."
                if payload.allow_retrieval_fallback
                else "I couldn't verify the generated answer."
            ),
            segments=[],
            citations=(
                _fallback_citations_from_evidence(budget_result.included_evidence)
                if payload.allow_retrieval_fallback
                else []
            ),
            retrieval_mode=payload.retrieval_mode,
            retrieval_latency_ms=retrieval_resp.retrieval_latency_ms,
            generation_latency_ms=round(total_gen_latency, 2),
            provider=llm_provider.provider_name,
            model=effective_model_name,
            provider_invocations=provider_invocations,
            external_http_attempts=external_http_attempts,
            fake_invocations=fake_invocations,
            retry_attempts=retry_attempts,
            repair_attempts=repair_attempts,
            prompt_tokens=total_prompt_tokens if saw_token_usage else None,
            completion_tokens=total_completion_tokens if saw_token_usage else None,
            total_tokens=total_tokens if saw_token_usage else None,
            consented=payload.external_processing_consented,
            fallback_used=payload.allow_retrieval_fallback,
            error_code=last_schema_error or "INVALID_MODEL_OUTPUT",
            max_messages_per_conversation=settings.max_messages_per_conversation,
            expected_embedding_model=embedding_provider.model_name,
            expected_embedding_version=embedding_provider.model_version,
        )

    # Phase 4: Persist only the verified result; final transactional authorization remains.
    assert verification is not None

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
        provider_invocations=provider_invocations,
        external_http_attempts=external_http_attempts,
        fake_invocations=fake_invocations,
        retry_attempts=retry_attempts,
        repair_attempts=repair_attempts,
        prompt_tokens=total_prompt_tokens if saw_token_usage else None,
        completion_tokens=total_completion_tokens if saw_token_usage else None,
        total_tokens=total_tokens if saw_token_usage else None,
        consented=payload.external_processing_consented,
        fallback_used=False,
        error_code=verification.failure_reason,
        max_messages_per_conversation=settings.max_messages_per_conversation,
        expected_embedding_model=embedding_provider.model_name,
        expected_embedding_version=embedding_provider.model_version,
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
    provider_invocations: int,
    external_http_attempts: int,
    fake_invocations: int,
    retry_attempts: int,
    repair_attempts: int,
    prompt_tokens: int | None,
    completion_tokens: int | None,
    total_tokens: int | None,
    consented: bool,
    fallback_used: bool,
    error_code: str | None,
    max_messages_per_conversation: int,
    expected_embedding_model: str,
    expected_embedding_version: str,
) -> ChatResponse:
    """Linearization point: lock session -> conversation, recheck quotas & sources, commit."""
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

        if conv.message_count + 2 > max_messages_per_conversation:
            raise ConflictError(
                f"Conversation reached its {max_messages_per_conversation}-message limit. "
                "Start a new conversation to continue.",
                error_code="CONVERSATION_MESSAGE_LIMIT_REACHED",
            )

        # Final transactional source revalidation before persisting grounded or fallback output
        if answer_status in ("answered", "retrieval_only_fallback"):
            if scope_doc_ids:
                ready_scope = set(
                    db.scalars(
                        select(DocumentRecord.id).where(
                            DocumentRecord.session_id == session_id,
                            DocumentRecord.id.in_(scope_doc_ids),
                            DocumentRecord.status == "ready",
                        )
                    )
                )
                if len(ready_scope) != len(set(scope_doc_ids)):
                    raise ConflictError(
                        "Source document was deleted before turn persistence completed.",
                        error_code="SOURCE_DELETED_DURING_GENERATION",
                    )
            if citations:
                cited_chunk_ids = list({cit.chunk_id for cit in citations})
                valid_chunks = set(
                    db.scalars(
                        select(DocumentChunkRecord.id)
                        .join(
                            DocumentRecord,
                            DocumentChunkRecord.document_id == DocumentRecord.id,
                        )
                        .where(
                            DocumentRecord.session_id == session_id,
                            DocumentRecord.status == "ready",
                            DocumentRecord.embedding_model == expected_embedding_model,
                            DocumentRecord.embedding_version == expected_embedding_version,
                            DocumentChunkRecord.id.in_(cited_chunk_ids),
                        )
                    )
                )
                if len(valid_chunks) != len(cited_chunk_ids):
                    raise ConflictError(
                        "Cited evidence was deleted before turn persistence completed.",
                        error_code="SOURCE_DELETED_DURING_GENERATION",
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
            outbound_attempts=external_http_attempts,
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
            outbound_attempts=external_http_attempts,
            provider_invocations=provider_invocations,
            external_http_attempts=external_http_attempts,
            fake_invocations=fake_invocations,
            retry_attempts=retry_attempts,
            repair_attempts=repair_attempts,
            prompt_tokens=prompt_tokens,
            completion_tokens=completion_tokens,
            total_tokens=total_tokens,
            fallback_used=fallback_used,
            error_code=error_code,
        )
