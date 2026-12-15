"""Tests for isolated PDF parsing, rejection rules, and timeout termination."""

import asyncio
import sys
from pathlib import Path

import pytest

from backend.app.core.errors import GatewayTimeoutError, UnprocessableEntityError
from backend.app.ingestion.pdf_parser import parse_pdf_isolated
from backend.tests.pdf_fixtures import (
    make_digital_pdf_bytes,
    make_encrypted_pdf_bytes,
    make_image_only_pdf_bytes,
    make_zero_page_pdf_bytes,
)


@pytest.mark.anyio
async def test_parse_valid_synthetic_corpus_preserves_pages(tmp_path: Path) -> None:
    sample_pdf = (
        Path(__file__).resolve().parents[2] / "data" / "samples" / "cs204_lecture_notes.pdf"
    )
    result = await parse_pdf_isolated(
        sample_pdf,
        max_pages=20,
        max_extracted_chars=500_000,
        timeout_seconds=15,
    )
    assert result.page_count == 4
    assert [p.page_number for p in result.pages] == [1, 2, 3, 4]
    assert "CS204-FICT" in result.pages[0].text
    assert "Hybrid RRF (k=60)" in result.pages[1].text
    assert "Reciprocal Rank Fusion" in result.pages[3].text


@pytest.mark.anyio
async def test_parse_rejects_malformed_pdf(tmp_path: Path) -> None:
    bad_pdf = tmp_path / "corrupt.pdf"
    bad_pdf.write_bytes(b"%PDF-1.7\nnot valid pdf objects %%%corrupt")

    with pytest.raises(UnprocessableEntityError) as exc_info:
        await parse_pdf_isolated(
            bad_pdf, max_pages=10, max_extracted_chars=100_000, timeout_seconds=10
        )
    assert exc_info.value.error_code == "MALFORMED_PDF"


@pytest.mark.anyio
async def test_parse_rejects_encrypted_pdf(tmp_path: Path) -> None:
    enc_pdf = tmp_path / "encrypted.pdf"
    enc_pdf.write_bytes(make_encrypted_pdf_bytes())

    with pytest.raises(UnprocessableEntityError) as exc_info:
        await parse_pdf_isolated(
            enc_pdf, max_pages=10, max_extracted_chars=100_000, timeout_seconds=10
        )
    assert exc_info.value.error_code == "PDF_ENCRYPTED"


@pytest.mark.anyio
async def test_parse_rejects_excessive_page_count(tmp_path: Path) -> None:
    many_pages = tmp_path / "many.pdf"
    many_pages.write_bytes(
        make_digital_pdf_bytes([f"Page {i} synthetic content line." for i in range(1, 7)])
    )

    with pytest.raises(UnprocessableEntityError) as exc_info:
        await parse_pdf_isolated(
            many_pages, max_pages=4, max_extracted_chars=100_000, timeout_seconds=10
        )
    assert exc_info.value.error_code == "PAGE_LIMIT_EXCEEDED"


@pytest.mark.anyio
async def test_parse_rejects_zero_page_and_blank_pdfs(tmp_path: Path) -> None:
    zero_pdf = tmp_path / "zero.pdf"
    zero_pdf.write_bytes(make_zero_page_pdf_bytes())
    with pytest.raises(UnprocessableEntityError) as exc_info:
        await parse_pdf_isolated(
            zero_pdf, max_pages=10, max_extracted_chars=100_000, timeout_seconds=10
        )
    assert exc_info.value.error_code == "EMPTY_DOCUMENT"

    blank_pdf = tmp_path / "blank.pdf"
    blank_pdf.write_bytes(make_digital_pdf_bytes(["   "]))
    with pytest.raises(UnprocessableEntityError) as exc_blank:
        await parse_pdf_isolated(
            blank_pdf, max_pages=10, max_extracted_chars=100_000, timeout_seconds=10
        )
    assert exc_blank.value.error_code == "EMPTY_DOCUMENT"


@pytest.mark.anyio
async def test_parse_detects_scanned_image_only_pdf_as_ocr_required(tmp_path: Path) -> None:
    scanned_pdf = tmp_path / "scanned.pdf"
    scanned_pdf.write_bytes(make_image_only_pdf_bytes(tmp_path))

    with pytest.raises(UnprocessableEntityError) as exc_info:
        await parse_pdf_isolated(
            scanned_pdf, max_pages=10, max_extracted_chars=100_000, timeout_seconds=10
        )
    assert exc_info.value.error_code == "OCR_REQUIRED"


@pytest.mark.anyio
async def test_parse_rejects_excessive_extracted_character_volume(tmp_path: Path) -> None:
    large_text_pdf = tmp_path / "dense_text.pdf"
    large_text_pdf.write_bytes(make_digital_pdf_bytes(["word " * 120]))

    with pytest.raises(UnprocessableEntityError) as exc_info:
        await parse_pdf_isolated(
            large_text_pdf, max_pages=10, max_extracted_chars=100, timeout_seconds=10
        )
    assert exc_info.value.error_code == "EXTRACTED_TEXT_LIMIT_EXCEEDED"


@pytest.mark.anyio
async def test_parse_kills_timed_out_subprocess_worker(tmp_path: Path) -> None:
    dummy_pdf = tmp_path / "dummy.pdf"
    dummy_pdf.write_bytes(make_digital_pdf_bytes(["Valid synthetic content for timeout test."]))

    with pytest.raises(GatewayTimeoutError) as exc_info:
        await parse_pdf_isolated(
            dummy_pdf,
            max_pages=10,
            max_extracted_chars=100_000,
            timeout_seconds=1,
            worker_cmd=[sys.executable, "-c", "import time; time.sleep(10)"],
        )
    assert exc_info.value.error_code == "PARSER_TIMEOUT"


@pytest.mark.anyio
async def test_parse_cancelling_task_terminates_and_reaps_subprocess(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from backend.app.ingestion import pdf_parser

    dummy_pdf = tmp_path / "cancel.pdf"
    dummy_pdf.write_bytes(make_digital_pdf_bytes(["Valid synthetic content for cancel test."]))

    spawned: list[asyncio.subprocess.Process] = []
    real_exec = asyncio.create_subprocess_exec

    async def tracking_exec(*args: object, **kwargs: object) -> asyncio.subprocess.Process:
        proc = await real_exec(*args, **kwargs)
        spawned.append(proc)
        return proc

    monkeypatch.setattr(pdf_parser.asyncio, "create_subprocess_exec", tracking_exec)

    task = asyncio.create_task(
        pdf_parser.parse_pdf_isolated(
            dummy_pdf,
            max_pages=10,
            max_extracted_chars=100_000,
            timeout_seconds=30,
            worker_cmd=[sys.executable, "-c", "import time; time.sleep(10)"],
        )
    )
    await asyncio.sleep(0.15)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task

    assert len(spawned) == 1
    assert spawned[0].returncode is not None
