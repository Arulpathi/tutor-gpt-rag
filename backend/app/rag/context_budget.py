"""Model-aware conservative context token budgeting for grounded generation."""

import json
import math
import re
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any
from uuid import UUID

from backend.app.core.errors import UnprocessableEntityError
from backend.app.providers.llm import LLMMessage
from backend.app.schemas.retrieval import RetrievedEvidenceItem

_SYMBOL_WORD_RE = re.compile(r"\w+|[^\w\s]")
_MESSAGE_FRAMING_OVERHEAD_TOKENS = 8
_PROMPT_SECTION_WRAPPER_OVERHEAD_TOKENS = 24


def escape_untrusted_text(raw: str) -> str:
    """Escape XML-like delimiters in untrusted text so evidence blocks cannot be closed early."""
    return (
        raw.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;").replace('"', "&quot;")
    )


def estimate_generation_tokens(text: str) -> int:
    """Conservatively estimate LLM generation tokens without using the BGE embedding tokenizer.

    Uses the upper bound of char-ratio (chars / 3.2) and symbol/word unit expansion
    plus per-block margin so dense technical identifiers and JSON never silently overflow.
    """
    if not text:
        return 0
    char_est = len(text) / 3.2
    unit_est = len(_SYMBOL_WORD_RE.findall(text)) * 1.35
    return math.ceil(max(char_est, unit_est)) + 4


@dataclass(frozen=True, slots=True)
class BudgetedEvidenceItem:
    """Whole, un-truncated evidence chunk assigned a server-generated evidence ID."""

    evidence_id: str
    item: RetrievedEvidenceItem
    estimated_tokens: int


@dataclass(frozen=True, slots=True)
class ContextBudgetResult:
    """Bounded prompt components accounting for history, evidence, output, and margin."""

    included_evidence: list[BudgetedEvidenceItem]
    included_history: list[LLMMessage]
    estimated_input_tokens: int
    available_evidence_tokens: int
    dropped_evidence_count: int
    dropped_history_count: int


def build_bounded_context(
    *,
    system_prompt: str,
    question: str,
    history_messages: Sequence[LLMMessage],
    retrieved_items: Sequence[RetrievedEvidenceItem],
    model_context_window: int,
    max_output_tokens: int,
    safety_margin_tokens: int,
    max_evidence_tokens: int,
    max_history_messages: int,
    response_json_schema: dict[str, Any] | None = None,
) -> ContextBudgetResult:
    """Select whole evidence chunks and recent history strictly within escaped model budget."""
    system_tokens = estimate_generation_tokens(system_prompt) + _MESSAGE_FRAMING_OVERHEAD_TOKENS
    escaped_question = escape_untrusted_text(question)
    question_tokens = (
        estimate_generation_tokens(f"<question>\n{escaped_question}\n</question>")
        + _MESSAGE_FRAMING_OVERHEAD_TOKENS
        + _PROMPT_SECTION_WRAPPER_OVERHEAD_TOKENS
    )
    schema_tokens = (
        estimate_generation_tokens(json.dumps(response_json_schema))
        if response_json_schema is not None
        else 0
    )

    fixed_tokens = (
        system_tokens + question_tokens + schema_tokens + max_output_tokens + safety_margin_tokens
    )
    remaining_budget = model_context_window - fixed_tokens
    if remaining_budget <= 128:
        raise UnprocessableEntityError(
            "Question and system instructions exceed the configured model context budget.",
            error_code="PROMPT_CONTEXT_EXCEEDED",
        )

    evidence_cap = min(max_evidence_tokens, int(remaining_budget * 0.75))

    # Deduplicate overlapping chunks by canonical chunk_id while preserving retrieval rank order.
    deduped_items: list[RetrievedEvidenceItem] = []
    seen_chunk_ids: set[UUID] = set()
    for item in retrieved_items:
        if item.chunk_id not in seen_chunk_ids:
            seen_chunk_ids.add(item.chunk_id)
            deduped_items.append(item)

    included_evidence: list[BudgetedEvidenceItem] = []
    used_evidence_tokens = 0
    dropped_evidence_count = 0

    for item in deduped_items:
        # Whole-chunk admission only: never truncate chunk text mid-passage.
        # Estimate on post-escaped filename & text so delimiter-heavy inputs never undercount.
        safe_name = escape_untrusted_text(item.filename)
        safe_text = escape_untrusted_text(item.text)
        serialized_block = (
            f'<evidence id="E{len(included_evidence) + 1}" filename="{safe_name}" '
            f'page="{item.page_number}">\n{safe_text}\n</evidence>'
        )
        chunk_tokens = estimate_generation_tokens(serialized_block)
        if used_evidence_tokens + chunk_tokens <= evidence_cap:
            ev_id = f"E{len(included_evidence) + 1}"
            included_evidence.append(
                BudgetedEvidenceItem(
                    evidence_id=ev_id,
                    item=item,
                    estimated_tokens=chunk_tokens,
                )
            )
            used_evidence_tokens += chunk_tokens
        else:
            dropped_evidence_count += 1

    history_budget = remaining_budget - used_evidence_tokens
    recent_slice = (
        list(history_messages[-max_history_messages:]) if max_history_messages > 0 else []
    )

    selected_reversed: list[LLMMessage] = []
    used_history_tokens = 0
    dropped_history_count = max(0, len(history_messages) - len(recent_slice))

    for msg in reversed(recent_slice):
        serialized_turn = f'  <turn role="{msg.role}">{escape_untrusted_text(msg.content)}</turn>'
        msg_tokens = estimate_generation_tokens(serialized_turn)
        if used_history_tokens + msg_tokens <= history_budget:
            selected_reversed.append(msg)
            used_history_tokens += msg_tokens
        else:
            dropped_history_count += 1

    included_history = list(reversed(selected_reversed))
    total_input_tokens = (
        system_tokens + question_tokens + schema_tokens + used_evidence_tokens + used_history_tokens
    )

    return ContextBudgetResult(
        included_evidence=included_evidence,
        included_history=included_history,
        estimated_input_tokens=total_input_tokens,
        available_evidence_tokens=evidence_cap,
        dropped_evidence_count=dropped_evidence_count,
        dropped_history_count=dropped_history_count,
    )


def validate_serialized_prompt_budget(
    messages: Sequence[LLMMessage],
    *,
    response_json_schema: dict[str, Any] | None,
    model_context_window: int,
    max_output_tokens: int,
    safety_margin_tokens: int,
) -> int:
    """Validate final serialized message + schema + output budget before calling an LLM.

    Uses the conservative char/symbol estimator over post-escaped, post-framed messages and
    serialized JSON schema (approximate; not an exact Groq/OpenAI BPE tokenizer).
    """
    message_tokens = sum(
        estimate_generation_tokens(msg.content) + _MESSAGE_FRAMING_OVERHEAD_TOKENS
        for msg in messages
    )
    schema_tokens = (
        estimate_generation_tokens(json.dumps(response_json_schema))
        if response_json_schema is not None
        else 0
    )
    total_required = message_tokens + schema_tokens + max_output_tokens + safety_margin_tokens
    if total_required > model_context_window:
        raise UnprocessableEntityError(
            "Serialized prompt and schema exceed the configured model context window.",
            error_code="PROMPT_CONTEXT_EXCEEDED",
        )
    return message_tokens + schema_tokens
