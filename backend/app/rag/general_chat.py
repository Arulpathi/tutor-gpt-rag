"""Separate, consent-gated conversational AI without access to document storage."""

import json
import re
import time
from collections.abc import Callable
from uuid import UUID

import httpx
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
from backend.app.rag.chat_service import ConversationTurnGuard
from backend.app.schemas.conversations import ChatRequest, ChatResponse
from backend.app.storage.budgets import (
    consume_persistent_global_budget_in_tx,
    consume_persistent_llm_budgets_in_tx,
)
from backend.app.storage.models import (
    ConversationMessageRecord,
    ConversationRecord,
    SessionRecord,
    utc_now,
)

CLOUDFLARE_MODEL = "@cf/google/gemma-4-26b-a4b-it"
MAX_OUTPUT_TOKENS = 800
MAX_INPUT_BYTES = 8_000
SYSTEM_PROMPT = (
    "You are TutorGPT, a helpful study and general knowledge assistant. "
    "Answer clearly, follow the user's language and requested format, and say when uncertain. "
    "You cannot access uploaded PDFs, live web search, files, or private data. "
    "Do not invent sources or claim that answers are document-verified. "
    "Use readable Markdown and concise explanations."
)
_GREETING = re.compile(
    r"(?:hi|he|hey|hello|good (?:morning|afternoon|evening)|thanks|thank you|வணக்கம்|नमस्ते|"
    r"namaste|namaskar|vanakkam|vanakam|nandri|நன்றி|धन्यवाद|dhanyavad)[!.?🙏 ]*",
    re.IGNORECASE,
)


class GeneralProviderFailure(Exception):
    """A sanitized upstream failure; never carry response bodies or credentials."""


def _provider_call(
    settings: Settings,
    provider: str,
    messages: list[dict[str, str]],
    emit: Callable[[str, str], None] | None = None,
) -> tuple[str, str]:
    if provider == "cloudflare":
        assert settings.cloudflare_account_id and settings.cloudflare_api_token
        url = (
            "https://api.cloudflare.com/client/v4/accounts/"
            f"{settings.cloudflare_account_id}/ai/v1/chat/completions"
        )
        key = settings.cloudflare_api_token.get_secret_value()
        model = CLOUDFLARE_MODEL
        payload = {
            "model": model,
            "messages": messages,
            "max_tokens": MAX_OUTPUT_TOKENS,
        }
    else:
        assert settings.groq_api_key
        url = "https://api.groq.com/openai/v1/chat/completions"
        key = settings.groq_api_key.get_secret_value()
        model = settings.groq_model
        payload = {
            "model": model,
            "messages": messages,
            "max_completion_tokens": MAX_OUTPUT_TOKENS,
        }
        if model.startswith("openai/gpt-oss-"):
            payload["reasoning_effort"] = "low"
    try:
        with httpx.Client(
            timeout=httpx.Timeout(20.0),
            follow_redirects=False,
            transport=httpx.HTTPTransport(retries=0),
        ) as client:
            if emit is not None:
                payload["stream"] = True
                pieces: list[str] = []
                total = 0
                finished = False
                deadline = time.monotonic() + 30
                with client.stream(
                    "POST", url, json=payload, headers={"Authorization": f"Bearer {key}"}
                ) as response:
                    if response.status_code != 200:
                        raise GeneralProviderFailure()
                    for line in response.iter_lines():
                        if time.monotonic() > deadline:
                            raise GeneralProviderFailure()
                        if not line.startswith("data:"):
                            continue
                        data = line[5:].strip()
                        if data == "[DONE]":
                            finished = True
                            break
                        choices = json.loads(data).get("choices", [])
                        if not choices:
                            continue
                        choice = choices[0]
                        delta = choice.get("delta", {}).get("content")
                        if isinstance(delta, str) and delta:
                            total += len(delta)
                            if total > 16_000:
                                raise GeneralProviderFailure()
                            pieces.append(delta)
                            emit("delta", delta)
                        if choice.get("finish_reason") in ("stop", "length"):
                            finished = True
                content = "".join(pieces).strip()
                if not finished or not content:
                    raise GeneralProviderFailure()
                return content, model
            response = client.post(url, json=payload, headers={"Authorization": f"Bearer {key}"})
        if response.status_code != 200:
            raise GeneralProviderFailure()
        content = response.json()["choices"][0]["message"]["content"]
        if not isinstance(content, str) or not content.strip() or len(content) > 16_000:
            raise GeneralProviderFailure()
        return content.strip(), model
    except (httpx.HTTPError, ValueError, KeyError, IndexError, TypeError, AttributeError) as exc:
        raise GeneralProviderFailure() from exc


def _locked_session(db: Session, session_id: UUID) -> SessionRecord:
    row = db.scalar(select(SessionRecord).where(SessionRecord.id == session_id).with_for_update())
    if row is None or ensure_utc(row.expires_at) <= utc_now():
        raise UnauthorizedError("Session expired or invalid.")
    return row


def _locked_conversation(
    db: Session, session_id: UUID, conversation_id: UUID
) -> ConversationRecord:
    conv = db.scalar(
        select(ConversationRecord)
        .where(
            ConversationRecord.id == conversation_id,
            ConversationRecord.session_id == session_id,
        )
        .with_for_update()
    )
    if conv is None:
        raise NotFoundError("Conversation not found.", error_code="CONVERSATION_NOT_FOUND")
    if conv.chat_mode != "general":
        raise ConflictError(
            "Start a new general chat. Document history is never shared with general AI.",
            error_code="CHAT_MODE_MISMATCH",
        )
    return conv


def _check_message_limit(conv: ConversationRecord, settings: Settings) -> None:
    if conv.message_count + 2 > settings.max_messages_per_conversation:
        raise ConflictError(
            "Conversation message limit reached. Start a new chat.",
            error_code="CONVERSATION_MESSAGE_LIMIT_REACHED",
        )


def _reserve(
    db: Session,
    settings: Settings,
    provider: str,
    messages: list[dict[str, str]],
) -> None:
    day = utc_now().date().isoformat()
    if provider == "cloudflare":
        # The UTF-8 byte count plus framing is a conservative tokenizer upper bound.
        # Reserve the full completion ceiling (including reasoning) before transmission.
        cost = (
            sum(len(m["content"].encode("utf-8")) + 64 for m in messages) * 10
            + MAX_OUTPUT_TOKENS * 28
        )
        consume_persistent_global_budget_in_tx(
            db,
            budget_key=f"general:cf:requests:{day}",
            limit=settings.general_cloudflare_daily_limit,
            window_seconds=86400,
            error_message="General AI daily allowance reached.",
        )
        consume_persistent_global_budget_in_tx(
            db,
            budget_key=f"general:cf:neurons:{day}",
            limit=settings.general_cloudflare_daily_millineurons,
            window_seconds=86400,
            cost=cost,
            error_message="General AI daily compute allowance reached.",
        )
        consume_persistent_global_budget_in_tx(
            db,
            budget_key="general:cf:minute",
            limit=6,
            window_seconds=60,
            error_message="General AI is busy.",
        )
    else:
        # Reserve separately and against the ORIGINAL Groq shared windows.
        # General chat therefore cannot increase the existing Groq daily ceiling.
        consume_persistent_global_budget_in_tx(
            db,
            budget_key="general:groq:daily",
            limit=settings.general_groq_daily_limit,
            window_seconds=86400,
            error_message="General fallback allowance reached.",
        )
        consume_persistent_llm_budgets_in_tx(db, settings)


def execute_general_chat(
    session_factory: sessionmaker[Session],
    *,
    session_id: UUID,
    payload: ChatRequest,
    settings: Settings,
    rate_limiter: SlidingWindowRateLimiter,
    conversation_guard: ConversationTurnGuard | None = None,
    emit: Callable[[str, str], None] | None = None,
) -> ChatResponse:
    """A general conversation never accesses PDFs or document-grounded history."""
    if payload.document_ids:
        raise UnprocessableEntityError(
            "General chat does not accept document scopes.",
            error_code="GENERAL_DOCUMENT_SCOPE_FORBIDDEN",
        )
    if len(payload.query) > settings.max_chat_message_chars:
        raise UnprocessableEntityError("Question is too long.", error_code="QUERY_TOO_LONG")
    greeting = bool(_GREETING.fullmatch(payload.query))
    if not greeting and not payload.general_processing_consented:
        raise UnprocessableEntityError(
            "Consent is required to send general chat prompts to external AI providers.",
            error_code="GENERAL_PROCESSING_CONSENT_REQUIRED",
        )
    allowed, retry_after = rate_limiter.check_and_record(
        f"general_turn:{session_id}", limit=12, window_seconds=60
    )
    if not allowed:
        raise RateLimitError("Too many messages. Please wait.", retry_after_seconds=retry_after)

    with session_factory() as db:
        session = _locked_session(db, session_id)
        if not greeting and session.general_ai_questions_used >= settings.general_chat_turn_limit:
            raise RateLimitError(
                "General AI question limit reached for this session.",
                retry_after_seconds=max(
                    1,
                    int((ensure_utc(session.expires_at) - utc_now()).total_seconds()) + 1,
                ),
            )
        if payload.conversation_id:
            conv = _locked_conversation(db, session_id, payload.conversation_id)
        else:
            count = (
                db.scalar(
                    select(func.count(ConversationRecord.id)).where(
                        ConversationRecord.session_id == session_id
                    )
                )
                or 0
            )
            if count >= settings.max_conversations_per_session:
                raise UnprocessableEntityError(
                    "Conversation limit reached.",
                    error_code="CONVERSATION_QUOTA_EXCEEDED",
                )
            conv = ConversationRecord(
                session_id=session_id,
                chat_mode="general",
                title=" ".join(payload.query.split())[:80],
                selected_document_ids_json="[]",
                message_count=0,
            )
            db.add(conv)
            db.flush()
        _check_message_limit(conv, settings)
        conversation_id = conv.id
        db.commit()

    if conversation_guard and not conversation_guard.try_acquire(conversation_id):
        raise ConflictError(
            "Another answer is in progress.", error_code="CONVERSATION_TURN_IN_PROGRESS"
        )
    try:
        return _run_turn(
            session_factory, session_id, conversation_id, payload, settings, greeting, emit
        )
    finally:
        if conversation_guard:
            conversation_guard.release(conversation_id)


def _run_turn(
    session_factory: sessionmaker[Session],
    session_id: UUID,
    conversation_id: UUID,
    payload: ChatRequest,
    settings: Settings,
    greeting: bool,
    emit: Callable[[str, str], None] | None = None,
) -> ChatResponse:
    with session_factory() as db:
        _locked_session(db, session_id)
        conv = _locked_conversation(db, session_id, conversation_id)
        _check_message_limit(conv, settings)
        history = list(
            db.scalars(
                select(ConversationMessageRecord)
                .where(
                    ConversationMessageRecord.conversation_id == conv.id,
                    ConversationMessageRecord.retrieval_mode == "general",
                )
                .order_by(ConversationMessageRecord.sequence_number.desc())
                .limit(8)
            )
        )
    language = {"en": "English", "ta": "Tamil", "hi": "Hindi"}.get(payload.answer_language)
    system_prompt = SYSTEM_PROMPT + (f" Respond in {language}." if language else "")
    messages = [{"role": "system", "content": system_prompt}]
    future = {"role": "user", "content": payload.query}
    size = len(system_prompt.encode()) + len(payload.query.encode())
    selected: list[dict[str, str]] = []
    if size > MAX_INPUT_BYTES:
        raise UnprocessableEntityError(
            "Question exceeds the general chat input budget.",
            error_code="QUERY_TOO_LONG",
        )
    failed_user_sequences = {
        record.sequence_number - 1
        for record in history
        if record.role == "assistant" and record.answer_status == "provider_error"
    }
    for record in history:
        if (
            record.answer_status == "provider_error"
            or record.sequence_number in failed_user_sequences
        ):
            continue
        size += len(record.content.encode())
        if size > MAX_INPUT_BYTES:
            break
        selected.append({"role": record.role, "content": record.content})
    messages.extend(reversed(selected))
    messages.append(future)

    attempts = 0
    provider, model = "local", "greeting" if greeting else "unavailable"
    greeting_language = payload.answer_language
    if greeting_language == "auto":
        if re.match(r"^(namas|dhany|[ऀ-ॿ])", payload.query, re.I):
            greeting_language = "hi"
        elif re.match(r"^(vana|nandri|[஀-௿])", payload.query, re.I):
            greeting_language = "ta"
    answer = {
        "ta": ("வணக்கம்! எந்தத் தலைப்பைப் பற்றியும் கேளுங்கள். PDF ஆவணங்களைக் கற்க Ask PDFs தேர்வு செய்யுங்கள்."),
        "hi": "नमस्ते! किसी भी विषय के बारे में पूछें या दस्तावेज़ पढ़ने के लिए Ask PDFs चुनें।",
    }.get(
        greeting_language,
        (
            "Hi! Ask me about any topic, or switch to Ask PDFs "
            "for cited answers from your documents."
        ),
    )
    error_code = None
    answer_status = "answered"
    started = time.perf_counter()
    if not greeting:
        candidates = []
        if (
            settings.cloudflare_account_id
            and settings.cloudflare_api_token
            and re.fullmatch(r"[0-9a-fA-F]{32}", settings.cloudflare_account_id)
        ):
            candidates.append("cloudflare")
        if (
            settings.general_groq_fallback_enabled
            and payload.allow_general_fallback
            and settings.groq_api_key
        ):
            candidates.append("groq")
        if settings.llm_provider == "fake":
            candidates = ["fake"]
        if not candidates:
            answer = (
                "General AI is not configured or fallback has not been enabled. "
                "Ask PDFs remains available."
            )
            error_code = "GENERAL_AI_UNAVAILABLE"
            answer_status = "provider_error"
        else:
            answer = (
                "General AI is temporarily unavailable or its shared allowance has been reached. "
                "Try again later."
            )
            error_code = "GENERAL_AI_UNAVAILABLE"
            answer_status = "provider_error"
        for candidate in candidates:
            try:
                with session_factory() as db:
                    session = _locked_session(db, session_id)
                    _check_message_limit(
                        _locked_conversation(db, session_id, conversation_id), settings
                    )
                    if (
                        attempts == 0
                        and session.general_ai_questions_used >= settings.general_chat_turn_limit
                    ):
                        raise RateLimitError(
                            "General session AI limit reached.", retry_after_seconds=60
                        )
                    if candidate != "fake":
                        _reserve(db, settings, candidate, messages)
                    if attempts == 0:
                        session.general_ai_questions_used += 1
                    db.commit()
            except RateLimitError:
                continue
            attempts += 1
            provider = candidate
            try:
                if candidate == "fake":
                    answer, model = (
                        "Simulated general answer for offline testing.",
                        "fake-general-v1",
                    )
                else:
                    if emit is None:
                        answer, model = _provider_call(settings, candidate, messages)
                    else:
                        answer, model = _provider_call(settings, candidate, messages, emit)
            except GeneralProviderFailure:
                if emit is not None:
                    emit("reset", "")
                continue
            error_code, answer_status = None, "answered"
            break

    latency = round((time.perf_counter() - started) * 1000, 2)
    with session_factory() as db:
        _locked_session(db, session_id)
        conv = _locked_conversation(db, session_id, conversation_id)
        _check_message_limit(conv, settings)
        now = utc_now()
        if conv.message_count == 0:
            conv.title = " ".join(payload.query.split())[:80]
        seq = conv.message_count + 1
        user = ConversationMessageRecord(
            conversation_id=conv.id,
            sequence_number=seq,
            role="user",
            content=payload.query,
            selected_document_ids_json="[]",
            citations_json="[]",
            retrieval_mode="general",
            answer_status="user_prompt",
            external_processing_consented=payload.general_processing_consented,
            created_at=now,
        )
        assistant = ConversationMessageRecord(
            conversation_id=conv.id,
            sequence_number=seq + 1,
            role="assistant",
            content=answer,
            selected_document_ids_json="[]",
            citations_json="[]",
            retrieval_mode="general",
            answer_status=answer_status,
            provider=provider,
            model=model,
            error_code=error_code,
            outbound_attempts=attempts if provider != "fake" else 0,
            generation_latency_ms=latency,
            external_processing_consented=payload.general_processing_consented,
            created_at=now,
        )
        conv.message_count += 2
        conv.updated_at = now
        db.add_all([user, assistant])
        db.flush()
        ids = (user.id, assistant.id)
        db.commit()
    return ChatResponse(
        conversation_id=conversation_id,
        user_message_id=ids[0],
        message_id=ids[1],
        answer_status=answer_status,
        answer_text=answer,
        segments=[],
        citations=[],
        retrieval_mode="general",
        retrieval_latency_ms=0,
        generation_latency_ms=latency,
        provider=provider,
        model=model,
        outbound_attempts=attempts if provider != "fake" else 0,
        provider_invocations=attempts,
        external_http_attempts=attempts if provider != "fake" else 0,
        fake_invocations=attempts if provider == "fake" else 0,
        fallback_used=provider == "groq",
        error_code=error_code,
    )
