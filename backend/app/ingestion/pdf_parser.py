"""Subprocess-isolated PDF parser wrapper with enforceable process termination."""

import asyncio
import json
import sys
from dataclasses import dataclass
from pathlib import Path

from backend.app.core.errors import GatewayTimeoutError, UnprocessableEntityError


@dataclass(frozen=True, slots=True)
class ExtractedPage:
    """Normalized page-level text extracted from a digital PDF."""

    page_number: int
    text: str


@dataclass(frozen=True, slots=True)
class ParsedPdfResult:
    """Structured digital PDF extraction output."""

    page_count: int
    extracted_char_count: int
    pages: list[ExtractedPage]


async def _terminate_and_reap(proc: asyncio.subprocess.Process) -> None:
    if proc.returncode is not None:
        return
    try:
        proc.kill()
    except ProcessLookupError:
        return
    await proc.wait()


async def parse_pdf_isolated(
    pdf_path: Path,
    *,
    max_pages: int,
    max_extracted_chars: int,
    timeout_seconds: int,
    worker_cmd: list[str] | None = None,
) -> ParsedPdfResult:
    """Parse PDF inside a cancellable child subprocess with guaranteed termination."""
    cmd = worker_cmd or [
        sys.executable,
        "-m",
        "backend.app.ingestion.pdf_worker",
        str(pdf_path),
        str(max_pages),
        str(max_extracted_chars),
    ]

    proc = await asyncio.create_subprocess_exec(
        *cmd,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
    )

    try:
        stdout_bytes, _stderr_bytes = await asyncio.wait_for(
            proc.communicate(),
            timeout=timeout_seconds,
        )
    except TimeoutError as exc:
        await _terminate_and_reap(proc)
        raise GatewayTimeoutError(
            "Document parsing exceeded the allowed processing timeout.",
            error_code="PARSER_TIMEOUT",
        ) from exc
    except BaseException:
        await asyncio.shield(_terminate_and_reap(proc))
        raise

    if proc.returncode != 0 or not stdout_bytes:
        raise UnprocessableEntityError(
            "Document parser failed to process the uploaded PDF.",
            error_code="MALFORMED_PDF",
        )

    try:
        payload = json.loads(stdout_bytes.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise UnprocessableEntityError(
            "Document parser returned an invalid response.",
            error_code="MALFORMED_PDF",
        ) from exc

    if not payload.get("ok"):
        raise UnprocessableEntityError(
            str(payload.get("message") or "Unable to parse uploaded PDF."),
            error_code=str(payload.get("error_code") or "MALFORMED_PDF"),
        )

    pages = [
        ExtractedPage(page_number=int(item["page_number"]), text=str(item["text"]))
        for item in payload.get("pages", [])
    ]
    return ParsedPdfResult(
        page_count=int(payload["page_count"]),
        extracted_char_count=int(payload["extracted_char_count"]),
        pages=pages,
    )
