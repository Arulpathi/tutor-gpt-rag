"""Tests for deterministic, token-aware, page-boundary-preserving chunking."""

from uuid import uuid4

import pytest

from backend.app.core.errors import UnprocessableEntityError
from backend.app.ingestion.chunker import chunk_pages, get_bge_tokenizer
from backend.app.ingestion.pdf_parser import ExtractedPage


def test_bge_tokenizer_loads_offline_with_expected_behavior() -> None:
    tokenizer = get_bge_tokenizer()
    enc = tokenizer.encode("CS204-FICT uses Hybrid RRF retrieval.", add_special_tokens=False)
    assert len(enc.ids) > 5
    assert len(enc.offsets) == len(enc.ids)


def test_chunker_respects_page_boundaries_and_exact_offsets() -> None:
    doc_id = uuid4()
    page1_text = " ".join(f"alpha{i}" for i in range(450))
    page2_text = " ".join(f"beta{i}" for i in range(180))
    pages = [
        ExtractedPage(page_number=1, text=page1_text),
        ExtractedPage(page_number=2, text=page2_text),
    ]

    chunks_a = chunk_pages(pages, document_id=doc_id, target_tokens=384, overlap_tokens=64)
    chunks_b = chunk_pages(pages, document_id=doc_id, target_tokens=384, overlap_tokens=64)

    assert chunks_a == chunks_b  # Deterministic output
    assert len(chunks_a) >= 3

    page_map = {p.page_number: p.text for p in pages}
    for idx, chunk in enumerate(chunks_a):
        assert chunk.chunk_index == idx
        assert 0 < chunk.token_count <= 384
        assert chunk.char_start >= 0
        assert chunk.char_end > chunk.char_start
        assert page_map[chunk.page_number][chunk.char_start : chunk.char_end] == chunk.text
        if chunk.page_number == 1:
            assert "beta" not in chunk.text
        if chunk.page_number == 2:
            assert "alpha" not in chunk.text


def test_chunker_produces_expected_token_overlap_within_page() -> None:
    doc_id = uuid4()
    words = [f"term{i}" for i in range(500)]
    pages = [ExtractedPage(page_number=1, text=" ".join(words))]

    chunks = chunk_pages(pages, document_id=doc_id, target_tokens=384, overlap_tokens=64)
    assert len(chunks) >= 2
    # Verify overlapping text exists between consecutive chunks on the same page
    assert chunks[1].char_start < chunks[0].char_end


def test_chunker_enforces_max_chunk_limit() -> None:
    doc_id = uuid4()
    pages = [ExtractedPage(page_number=1, text=" ".join(["token"] * 900))]
    with pytest.raises(UnprocessableEntityError) as exc_info:
        chunk_pages(pages, document_id=doc_id, target_tokens=64, overlap_tokens=16, max_chunks=3)
    assert exc_info.value.error_code == "CHUNK_LIMIT_EXCEEDED"


def test_chunker_verifies_independent_token_lengths_unicode_and_long_words() -> None:
    tokenizer = get_bge_tokenizer()
    doc_id = uuid4()
    unicode_page = (
        "Section α-1: Café résumé naïve ∑ᵢ xᵢ = 1.0 日本語テスト. " + ("word " * 120)
    ).strip()
    long_word_page = ("CS204FICT" * 140) + " end-marker"
    pages = [
        ExtractedPage(page_number=1, text=unicode_page),
        ExtractedPage(page_number=2, text=long_word_page),
    ]

    chunks = chunk_pages(
        pages,
        document_id=doc_id,
        target_tokens=64,
        overlap_tokens=12,
        max_model_tokens=512,
    )
    page_map = {p.page_number: p.text for p in pages}
    assert len(chunks) >= 4
    for chunk in chunks:
        assert page_map[chunk.page_number][chunk.char_start : chunk.char_end] == chunk.text
        re_content = len(tokenizer.encode(chunk.text, add_special_tokens=False).ids)
        re_with_specials = len(tokenizer.encode(chunk.text, add_special_tokens=True).ids)
        assert chunk.token_count == re_content
        assert 0 < re_content <= 64
        assert re_with_specials <= 512
