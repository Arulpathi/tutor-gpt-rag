"""Deterministic structured-output, citation ID, quote, and PG ownership verification."""

import json
import re
import unicodedata
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, Field, ValidationError
from sqlalchemy import select
from sqlalchemy.orm import Session

from backend.app.core.errors import UnauthorizedError
from backend.app.core.security import ensure_utc
from backend.app.rag.context_budget import BudgetedEvidenceItem
from backend.app.schemas.conversations import (
    ChatAnswerSegment,
    EvidenceQuoteRef,
    VerifiedCitation,
)
from backend.app.storage.models import (
    DocumentChunkRecord,
    DocumentRecord,
    SessionRecord,
    utc_now,
)


class _RawEvidenceQuote(BaseModel):
    evidence_id: str = Field(..., min_length=2, max_length=16)
    quote: str = Field(..., min_length=1, max_length=600)


class _RawAnswerSegment(BaseModel):
    claim: str = Field(..., min_length=1, max_length=2000)
    citations: list[_RawEvidenceQuote] = Field(..., min_length=1, max_length=10)


class _RawStructuredAnswer(BaseModel):
    status: Literal["answered", "insufficient_evidence"]
    segments: list[_RawAnswerSegment] = Field(default_factory=list, max_length=20)


@dataclass(frozen=True, slots=True)
class CitationVerificationResult:
    """Outcome of schema and citation validation against canonical PostgreSQL evidence."""

    valid_schema: bool
    citations_verified: bool
    answer_status: Literal["answered", "insufficient_evidence"]
    answer_text: str
    segments: list[ChatAnswerSegment]
    citations: list[VerifiedCitation]
    failure_reason: str | None = None


_JSON_FENCE_RE = re.compile(r"^```(?:json)?\s*|\s*```$", re.IGNORECASE)
_UNICODE_PUNCT_TRANSLATION = str.maketrans(
    {
        "\u2010": "-",
        "\u2011": "-",
        "\u2012": "-",
        "\u2013": "-",
        "\u2014": "-",
        "\u2015": "-",
        "\u2212": "-",
        "\u2018": "'",
        "\u2019": "'",
        "\u201c": '"',
        "\u201d": '"',
    }
)


def _normalize_for_quote_match(text: str) -> str:
    # Fold Unicode compatibility spaces and typographic dashes/quotes emitted by LLMs.
    normalized = unicodedata.normalize("NFKC", text).translate(_UNICODE_PUNCT_TRANSLATION)
    return " ".join(normalized.lower().split())


def _extract_json_text(raw_text: str) -> str:
    cleaned = raw_text.strip()
    if cleaned.startswith("```"):
        cleaned = _JSON_FENCE_RE.sub("", cleaned).strip()
    return cleaned


def validate_structured_json(raw_text: str) -> tuple[_RawStructuredAnswer | None, str | None]:
    """Parse and Pydantic-validate model output without exposing raw text to clients."""
    try:
        parsed_obj = json.loads(_extract_json_text(raw_text))
    except (ValueError, TypeError):
        return None, "MALFORMED_JSON"

    try:
        structured = _RawStructuredAnswer.model_validate(parsed_obj)
    except ValidationError:
        return None, "INVALID_RESPONSE_SCHEMA"

    return structured, None


def verify_citations_and_evidence(
    db: Session,
    *,
    structured: _RawStructuredAnswer,
    supplied_evidence: Sequence[BudgetedEvidenceItem],
    session_id: UUID,
    expected_embedding_model: str,
    expected_embedding_version: str,
) -> CitationVerificationResult:
    """Validate citations against supplied evidence IDs, quotes, and live PostgreSQL state.

    Note: Deterministic validation confirms evidence ID membership, quote substring presence,
    unexpired session state, and ready document state; it does NOT claim semantic entailment.
    """
    session_row = db.scalar(select(SessionRecord).where(SessionRecord.id == session_id))
    if session_row is None or ensure_utc(session_row.expires_at) <= utc_now():
        raise UnauthorizedError("Session is invalid or expired.")

    if structured.status == "insufficient_evidence":
        return CitationVerificationResult(
            valid_schema=True,
            citations_verified=True,
            answer_status="insufficient_evidence",
            answer_text=(
                "The currently selected documents do not contain sufficient verified evidence "
                "to answer this question."
            ),
            segments=[],
            citations=[],
            failure_reason=None,
        )

    if not structured.segments:
        return CitationVerificationResult(
            valid_schema=True,
            citations_verified=False,
            answer_status="insufficient_evidence",
            answer_text=(
                "Unable to verify grounded citations for this response; refusing unverified claims."
            ),
            segments=[],
            citations=[],
            failure_reason="EMPTY_SEGMENTS_IN_ANSWERED_STATUS",
        )

    evidence_by_id = {entry.evidence_id: entry.item for entry in supplied_evidence}
    referenced_ids: list[str] = []
    seen_ref_ids: set[str] = set()

    # 1. Verify each cited evidence ID exists and its paired quote occurs verbatim in THAT chunk.
    for seg in structured.segments:
        if not seg.citations:
            return CitationVerificationResult(
                valid_schema=True,
                citations_verified=False,
                answer_status="insufficient_evidence",
                answer_text=(
                    "Answer omitted required evidence citations; refusing unverified claims."
                ),
                segments=[],
                citations=[],
                failure_reason="MISSING_SEGMENT_CITATIONS",
            )
        for cit in seg.citations:
            if cit.evidence_id not in evidence_by_id:
                return CitationVerificationResult(
                    valid_schema=True,
                    citations_verified=False,
                    answer_status="insufficient_evidence",
                    answer_text=(
                        "Model cited an unknown or unsupplied evidence ID; refusing response."
                    ),
                    segments=[],
                    citations=[],
                    failure_reason="UNKNOWN_EVIDENCE_ID",
                )
            ev_text_norm = _normalize_for_quote_match(evidence_by_id[cit.evidence_id].text)
            quote_norm = _normalize_for_quote_match(cit.quote)
            if len(quote_norm) < 4 or quote_norm not in ev_text_norm:
                return CitationVerificationResult(
                    valid_schema=True,
                    citations_verified=False,
                    answer_status="insufficient_evidence",
                    answer_text=(
                        "Supporting quote could not be verified in its cited canonical evidence "
                        "excerpt; refusing response."
                    ),
                    segments=[],
                    citations=[],
                    failure_reason="QUOTE_MISMATCH",
                )
            if cit.evidence_id not in seen_ref_ids:
                seen_ref_ids.add(cit.evidence_id)
                referenced_ids.append(cit.evidence_id)

    # 2. Authoritative PostgreSQL revalidation of every cited chunk's ownership & ready state.
    cited_chunk_ids = [evidence_by_id[ev_id].chunk_id for ev_id in referenced_ids]
    pg_rows = db.execute(
        select(DocumentChunkRecord, DocumentRecord)
        .join(DocumentRecord, DocumentChunkRecord.document_id == DocumentRecord.id)
        .where(
            DocumentRecord.session_id == session_id,
            DocumentRecord.status == "ready",
            DocumentRecord.embedding_model == expected_embedding_model,
            DocumentRecord.embedding_version == expected_embedding_version,
            DocumentChunkRecord.id.in_(cited_chunk_ids),
        )
    ).all()
    pg_by_chunk_id = {chunk.id: (chunk, doc) for chunk, doc in pg_rows}

    if len(pg_by_chunk_id) != len(set(cited_chunk_ids)):
        return CitationVerificationResult(
            valid_schema=True,
            citations_verified=False,
            answer_status="insufficient_evidence",
            answer_text=(
                "One or more cited documents were deleted or modified before completion; "
                "refusing stale response."
            ),
            segments=[],
            citations=[],
            failure_reason="STALE_OR_DELETED_SOURCE",
        )

    # 3. Construct verified segments & canonical PostgreSQL citations.
    quote_by_ev_id: dict[str, str] = {}
    for seg in structured.segments:
        for cit in seg.citations:
            quote_by_ev_id.setdefault(cit.evidence_id, cit.quote.strip())

    verified_citations: list[VerifiedCitation] = []
    for ev_id in referenced_ids:
        item = evidence_by_id[ev_id]
        chunk, doc = pg_by_chunk_id[item.chunk_id]
        excerpt = quote_by_ev_id.get(ev_id) or " ".join(chunk.text.split())[:220]
        verified_citations.append(
            VerifiedCitation(
                evidence_id=ev_id,
                chunk_id=chunk.id,
                chunk_uid=chunk.chunk_uid,
                document_id=doc.id,
                filename=doc.filename,
                page_number=chunk.page_number,
                chunk_index=chunk.chunk_index,
                char_start=chunk.char_start,
                char_end=chunk.char_end,
                excerpt=excerpt[:400],
                source_deleted=False,
            )
        )

    verified_segments = [
        ChatAnswerSegment(
            claim=seg.claim.strip(),
            citations=[
                EvidenceQuoteRef(evidence_id=cit.evidence_id, quote=cit.quote.strip())
                for cit in seg.citations
            ],
        )
        for seg in structured.segments
    ]
    answer_text = "\n\n".join(
        f"{seg.claim} [{', '.join(dict.fromkeys(c.evidence_id for c in seg.citations))}]"
        for seg in verified_segments
    )

    return CitationVerificationResult(
        valid_schema=True,
        citations_verified=True,
        answer_status="answered",
        answer_text=answer_text,
        segments=verified_segments,
        citations=verified_citations,
        failure_reason=None,
    )
