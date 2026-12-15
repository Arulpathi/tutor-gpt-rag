"""Isolated subprocess worker for untrusted digital PDF text extraction."""

import json
import re
import sys
import zlib
from pathlib import Path

from pypdf import PdfReader
from pypdf.errors import FileNotDecryptedError, PdfReadError

try:
    import resource
except ImportError:  # pragma: no cover - Windows does not ship POSIX resource module
    resource = None  # type: ignore[assignment]

_MIN_EXTRACTABLE_CHARS = 20
_MAX_WORKER_MEMORY_BYTES = 512 * 1024 * 1024


def normalize_page_text(raw_text: str) -> str:
    """Normalize PDF page text while preserving paragraph structure."""
    text = raw_text.replace("\r\n", "\n").replace("\r", "\n").replace("\x00", "")
    lines = [re.sub(r"[ \t]+", " ", line).strip() for line in text.split("\n")]
    joined = "\n".join(lines)
    joined = re.sub(r"\n{3,}", "\n\n", joined)
    return joined.strip()


def _page_has_images(page: object) -> bool:
    try:
        resources = page.get("/Resources")  # type: ignore[attr-defined]
        if resources is None:
            return False
        resolved_resources = (
            resources.get_object() if hasattr(resources, "get_object") else resources
        )
        xobjects = (
            resolved_resources.get("/XObject") if hasattr(resolved_resources, "get") else None
        )
        if xobjects is None:
            return False
        resolved_xobj = xobjects.get_object() if hasattr(xobjects, "get_object") else xobjects
        for key in resolved_xobj:
            obj = resolved_xobj[key]
            resolved = obj.get_object() if hasattr(obj, "get_object") else obj
            if hasattr(resolved, "get") and resolved.get("/Subtype") == "/Image":
                return True
    except Exception:
        return False
    return False


def extract_pdf_pages(
    pdf_path: Path,
    *,
    max_pages: int,
    max_extracted_chars: int,
) -> dict[str, object]:
    """Parse a digital PDF page-by-page with bounded page and character limits."""
    try:
        reader = PdfReader(str(pdf_path), strict=False)
    except (PdfReadError, ValueError, EOFError, OSError, zlib.error):
        return {
            "ok": False,
            "error_code": "MALFORMED_PDF",
            "message": "The uploaded file is not a valid readable PDF.",
        }

    if reader.is_encrypted:
        return {
            "ok": False,
            "error_code": "PDF_ENCRYPTED",
            "message": "Encrypted or password-protected PDFs are not supported.",
        }

    try:
        page_count = len(reader.pages)
    except (PdfReadError, ValueError, EOFError, zlib.error):
        return {
            "ok": False,
            "error_code": "MALFORMED_PDF",
            "message": "Unable to read PDF page tree.",
        }

    if page_count == 0:
        return {
            "ok": False,
            "error_code": "EMPTY_DOCUMENT",
            "message": "The uploaded PDF contains zero pages.",
        }

    if page_count > max_pages:
        return {
            "ok": False,
            "error_code": "PAGE_LIMIT_EXCEEDED",
            "message": f"PDF page count ({page_count}) exceeds maximum allowed ({max_pages}).",
        }

    pages: list[dict[str, object]] = []
    total_extracted_chars = 0
    total_non_ws_chars = 0
    any_images = False

    for index, page in enumerate(reader.pages, start=1):
        try:
            raw_text = page.extract_text() or ""
        except FileNotDecryptedError:
            return {
                "ok": False,
                "error_code": "PDF_ENCRYPTED",
                "message": "Encrypted PDF content cannot be processed.",
            }
        except (PdfReadError, ValueError, EOFError, zlib.error, KeyError, IndexError):
            return {
                "ok": False,
                "error_code": "MALFORMED_PDF",
                "message": f"Failed to extract text from PDF page {index}.",
            }

        normalized = normalize_page_text(raw_text)
        total_extracted_chars += len(normalized)
        if total_extracted_chars > max_extracted_chars:
            return {
                "ok": False,
                "error_code": "EXTRACTED_TEXT_LIMIT_EXCEEDED",
                "message": "Extracted document text exceeds maximum allowed limit.",
            }

        total_non_ws_chars += len("".join(normalized.split()))
        if not any_images and _page_has_images(page):
            any_images = True

        pages.append({"page_number": index, "text": normalized})

    if total_non_ws_chars < _MIN_EXTRACTABLE_CHARS:
        if any_images:
            return {
                "ok": False,
                "error_code": "OCR_REQUIRED",
                "message": "Scanned or image-only PDF detected; OCR is not yet supported.",
            }
        return {
            "ok": False,
            "error_code": "EMPTY_DOCUMENT",
            "message": "The uploaded PDF contains no extractable text.",
        }

    return {
        "ok": True,
        "page_count": page_count,
        "extracted_char_count": total_extracted_chars,
        "pages": pages,
    }


def _apply_posix_memory_limit() -> None:
    if resource is None or not hasattr(resource, "RLIMIT_AS"):
        return
    try:
        soft, hard = resource.getrlimit(resource.RLIMIT_AS)
        target = _MAX_WORKER_MEMORY_BYTES
        if hard != resource.RLIM_INFINITY:
            target = min(target, hard)
        if soft == resource.RLIM_INFINITY or soft > target:
            resource.setrlimit(resource.RLIMIT_AS, (target, hard))
    except (OSError, ValueError):
        pass


def main(argv: list[str]) -> int:
    if len(argv) != 4:
        sys.stdout.write(
            json.dumps(
                {
                    "ok": False,
                    "error_code": "MALFORMED_PDF",
                    "message": "Invalid PDF worker arguments.",
                }
            )
        )
        return 1

    _apply_posix_memory_limit()
    pdf_path = Path(argv[1])
    max_pages = int(argv[2])
    max_chars = int(argv[3])
    result = extract_pdf_pages(
        pdf_path,
        max_pages=max_pages,
        max_extracted_chars=max_chars,
    )
    sys.stdout.write(json.dumps(result, ensure_ascii=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
