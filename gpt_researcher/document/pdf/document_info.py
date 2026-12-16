"""Reads document-level facts (page count, title, author) before pages are parsed."""

import io
import logging

import pypdf
import pypdfium2 as pdfium

from .models import DocumentInfo
from .pdfium_utils import PDFIUM_LOCK

logger = logging.getLogger(__name__)


def read_document_info(pdf: bytes) -> DocumentInfo:
    """Read the page count and metadata with pypdfium2, falling back to pypdf.

    Raises if neither library can open the PDF.
    """
    try:
        return _read_with_pdfium(pdf)
    except Exception as e:
        logger.warning(f"pypdfium2 could not open the PDF, reading its info with pypdf: {e}")
        return _read_with_pypdf(pdf)


def _read_with_pdfium(pdf: bytes) -> DocumentInfo:
    with PDFIUM_LOCK:
        document = pdfium.PdfDocument(pdf)
        try:
            metadata = document.get_metadata_dict(skip_empty=True)
            page_count = len(document)
        finally:
            document.close()
    return DocumentInfo(
        page_count=page_count,
        title=(metadata.get("Title") or "").strip(),
        author=(metadata.get("Author") or "").strip(),
    )


def _read_with_pypdf(pdf: bytes) -> DocumentInfo:
    reader = pypdf.PdfReader(io.BytesIO(pdf))
    metadata = reader.metadata
    return DocumentInfo(
        page_count=len(reader.pages),
        title=((metadata.title if metadata else None) or "").strip(),
        author=((metadata.author if metadata else None) or "").strip(),
    )
