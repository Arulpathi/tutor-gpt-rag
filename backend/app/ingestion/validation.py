"""Upload filename sanitization, magic-byte validation, and bounded temp streaming."""

import hashlib
import re
from pathlib import Path
from uuid import uuid4

from fastapi import UploadFile

from backend.app.core.errors import (
    BadRequestError,
    PayloadTooLargeError,
    UnsupportedMediaTypeError,
)

_CHUNK_READ_BYTES = 65_536
_PDF_MAGIC = b"%PDF-"
_SAFE_FILENAME_RE = re.compile(r"[^A-Za-z0-9._ -]+")


def sanitize_display_filename(raw_name: str | None) -> str:
    """Sanitize a client-supplied filename for safe metadata display."""
    if not raw_name:
        raise UnsupportedMediaTypeError(
            "Filename with .pdf extension is required.",
            error_code="UNSUPPORTED_FILE_TYPE",
        )
    base = raw_name.replace("\\", "/").split("/")[-1].replace("\x00", "").strip()
    cleaned = _SAFE_FILENAME_RE.sub("_", base)
    cleaned = re.sub(r"\s+", " ", cleaned).strip(" .")
    if not cleaned.lower().endswith(".pdf"):
        raise UnsupportedMediaTypeError(
            "Only digital PDF (.pdf) files are supported.",
            error_code="UNSUPPORTED_FILE_TYPE",
        )
    stem = cleaned[:-4].strip(" ._") or "document"
    return f"{stem[:116]}.pdf"


def validate_pdf_magic_bytes(header: bytes) -> None:
    """Verify the uploaded byte stream starts with a PDF file signature."""
    if not header.startswith(_PDF_MAGIC):
        raise UnsupportedMediaTypeError(
            "File signature does not match a valid PDF document.",
            error_code="INVALID_PDF_SIGNATURE",
        )


async def stream_upload_to_temp(
    upload_file: UploadFile,
    *,
    temp_dir: Path,
    max_bytes: int,
) -> tuple[Path, int, str]:
    """Stream UploadFile in fixed chunks to a server-generated UUID temp file."""
    temp_dir.mkdir(parents=True, exist_ok=True)
    temp_path = temp_dir / f"{uuid4().hex}.pdf"

    hasher = hashlib.sha256()
    total_bytes = 0
    header_checked = False

    try:
        with temp_path.open("wb") as handle:
            while True:
                chunk = await upload_file.read(_CHUNK_READ_BYTES)
                if not chunk:
                    break
                if not header_checked:
                    validate_pdf_magic_bytes(chunk[:16])
                    header_checked = True
                total_bytes += len(chunk)
                if total_bytes > max_bytes:
                    raise PayloadTooLargeError(
                        f"File exceeds maximum allowed size of {max_bytes} bytes.",
                        error_code="FILE_TOO_LARGE",
                    )
                hasher.update(chunk)
                handle.write(chunk)

        if total_bytes == 0:
            raise BadRequestError("Uploaded file is empty.", error_code="EMPTY_FILE")

        return temp_path, total_bytes, hasher.hexdigest()
    except Exception:
        temp_path.unlink(missing_ok=True)
        raise
