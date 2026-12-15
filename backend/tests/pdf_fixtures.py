"""Helpers for building synthetic valid, encrypted, empty, and image-only PDFs in tests."""

import io
from pathlib import Path

from pypdf import PdfWriter
from reportlab.lib.pagesizes import letter
from reportlab.pdfgen import canvas


def make_digital_pdf_bytes(pages: list[str]) -> bytes:
    """Create a valid digital PDF containing the given text strings per page."""
    buffer = io.BytesIO()
    pdf = canvas.Canvas(buffer, pagesize=letter)
    for page_text in pages:
        text_obj = pdf.beginText(40, 750)
        for line in page_text.splitlines() or [""]:
            text_obj.textLine(line)
        pdf.drawText(text_obj)
        pdf.showPage()
    pdf.save()
    return buffer.getvalue()


def make_encrypted_pdf_bytes(text: str = "Confidential synthetic text") -> bytes:
    """Create a password-encrypted PDF from synthetic content."""
    raw = make_digital_pdf_bytes([text])
    writer = PdfWriter(clone_from=io.BytesIO(raw))
    writer.encrypt("test-password")
    out = io.BytesIO()
    writer.write(out)
    return out.getvalue()


def make_zero_page_pdf_bytes() -> bytes:
    """Create a syntactically valid PDF with zero pages."""
    writer = PdfWriter()
    out = io.BytesIO()
    writer.write(out)
    return out.getvalue()


def make_image_only_pdf_bytes(tmp_path: Path) -> bytes:
    """Create a PDF containing an embedded image XObject and zero extractable text."""
    ppm_path = tmp_path / "blank_scan.ppm"
    # Minimal valid binary P6 PPM image (2x2 pixels)
    ppm_path.write_bytes(b"P6\n2 2\n255\n" + b"\xff\xff\xff\x00\x00\x00" * 4)

    buffer = io.BytesIO()
    pdf = canvas.Canvas(buffer, pagesize=letter)
    pdf.drawImage(str(ppm_path), 100, 600, width=100, height=100)
    pdf.showPage()
    pdf.save()
    return buffer.getvalue()
