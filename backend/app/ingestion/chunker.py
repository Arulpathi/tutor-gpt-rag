"""Deterministic, token-aware, page-boundary-preserving document chunker."""

import hashlib
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
from uuid import UUID

from tokenizers import Tokenizer

from backend.app.core.errors import UnprocessableEntityError
from backend.app.ingestion.pdf_parser import ExtractedPage

_TOKENIZER_PATH = (
    Path(__file__).resolve().parent / "assets" / "bge_small_en_v1_5" / "tokenizer.json"
)


@dataclass(frozen=True, slots=True)
class DocumentChunkData:
    """Deterministic page-aware chunk ready for persistence."""

    page_number: int
    chunk_index: int
    chunk_uid: str
    text: str
    token_count: int
    char_start: int
    char_end: int


@lru_cache(maxsize=1)
def get_bge_tokenizer() -> Tokenizer:
    """Lazily load the offline BAAI/bge-small-en-v1.5 WordPiece tokenizer."""
    return Tokenizer.from_file(str(_TOKENIZER_PATH))


def _trim_slice_offsets(page_text: str, start: int, end: int) -> tuple[int, int, str]:
    while start < end and page_text[start].isspace():
        start += 1
    while end > start and page_text[end - 1].isspace():
        end -= 1
    return start, end, page_text[start:end]


def chunk_pages(
    pages: list[ExtractedPage],
    *,
    document_id: UUID,
    target_tokens: int = 384,
    overlap_tokens: int = 64,
    max_chunks: int = 600,
    tokenizer: Tokenizer | None = None,
) -> list[DocumentChunkData]:
    """Split extracted pages into deterministic token-bounded chunks without crossing pages."""
    if overlap_tokens < 0 or target_tokens <= 0 or overlap_tokens >= target_tokens:
        raise ValueError("Invalid chunking parameters: require 0 <= overlap_tokens < target_tokens")

    active_tokenizer = tokenizer or get_bge_tokenizer()
    chunks: list[DocumentChunkData] = []
    chunk_index = 0

    for page in pages:
        if not page.text.strip():
            continue

        encoding = active_tokenizer.encode(page.text, add_special_tokens=False)
        total_tokens = len(encoding.ids)
        offsets = encoding.offsets
        if total_tokens == 0:
            continue

        start_tok = 0
        while start_tok < total_tokens:
            end_tok = min(start_tok + target_tokens, total_tokens)

            # Snap backward within a small tail window to avoid splitting mid-word when not at EOF.
            if end_tok < total_tokens:
                min_snap = max(start_tok + overlap_tokens + 1, end_tok - 32)
                for candidate in range(end_tok, min_snap, -1):
                    if offsets[candidate][0] > offsets[candidate - 1][1]:
                        end_tok = candidate
                        break

            raw_start = int(offsets[start_tok][0])
            raw_end = int(offsets[end_tok - 1][1])
            char_start, char_end, text_slice = _trim_slice_offsets(page.text, raw_start, raw_end)

            if text_slice and char_end > char_start:
                token_count = end_tok - start_tok
                chunk_uid = hashlib.sha256(
                    f"{document_id}:{page.page_number}:{chunk_index}:{char_start}:{char_end}".encode()
                ).hexdigest()[:32]
                chunks.append(
                    DocumentChunkData(
                        page_number=page.page_number,
                        chunk_index=chunk_index,
                        chunk_uid=chunk_uid,
                        text=text_slice,
                        token_count=token_count,
                        char_start=char_start,
                        char_end=char_end,
                    )
                )
                chunk_index += 1
                if len(chunks) > max_chunks:
                    raise UnprocessableEntityError(
                        f"Document chunk count exceeds maximum allowed ({max_chunks}).",
                        error_code="CHUNK_LIMIT_EXCEEDED",
                    )

            if end_tok >= total_tokens:
                break
            start_tok = max(start_tok + 1, end_tok - overlap_tokens)

    if not chunks:
        raise UnprocessableEntityError(
            "Document produced zero valid chunks after text extraction.",
            error_code="EMPTY_DOCUMENT",
        )
    return chunks
