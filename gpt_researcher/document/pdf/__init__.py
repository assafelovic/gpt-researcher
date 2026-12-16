"""Page-by-page PDF parsing: each page is routed to the backend best suited to it.

PDFLoader (gpt_researcher.document.pdf_loader) is the public entry point;
this package is the engine behind it.
"""

import logging
import os
from functools import cache

from .backends import DoclingBackend, OcrBackend, PageBackend, TableBackend, TextBackend, VisionBackend
from .page_classifier import PageClassifier, Thresholds
from .engine import PDFEngine
from .models import DocumentInfo, PageClassification, PageFeatures, PageResult, PageType, ParsedPDF
from .registry import BackendRegistry


logger = logging.getLogger(__name__)

# Every backend, by name. The registry drops the ones that cannot run here (optional
# dependency not installed, models not downloaded, vision switched off or without an API key),
# and builds each page type's ladder from what the rest declare (cost, handles).
BACKENDS = {
    "text": TextBackend,
    "table": TableBackend,
    "ocr": OcrBackend,
    "docling": DoclingBackend,
    "vision": VisionBackend,  # handles every page type, so it comes last on every ladder
}


@cache
def get_engine() -> PDFEngine:
    """The engine PDFLoader uses. Built once per process and shared by every PDFLoader.

    PDF_BACKENDS (optional, comma-separated, e.g. "text" or "text,table,ocr") limits which
    backends may be used; unset means all of them. The text backend is always kept: it is
    every page's fallback. Read once, like everything here: a change needs a restart (or
    get_engine.cache_clear()).
    """
    allowed = _allowed_backends()
    return PDFEngine(
        classifier=PageClassifier(),
        registry=BackendRegistry([cls() for name, cls in BACKENDS.items() if name in allowed]),
    )


def _allowed_backends() -> set[str]:
    known = set(BACKENDS)
    setting = os.getenv("PDF_BACKENDS", "").strip()
    if not setting:
        return set(known)
    names = {n.strip().lower() for n in setting.split(",") if n.strip()}
    unknown = names - known
    if unknown:
        logger.warning(f"PDF_BACKENDS: unknown backend(s) ignored: {', '.join(sorted(unknown))} (known: {', '.join(sorted(known))})")
    return (names & known) | {"text"}


__all__ = [
    "BackendRegistry",
    "DoclingBackend",
    "DocumentInfo",
    "OcrBackend",
    "PDFEngine",
    "PageBackend",
    "PageClassification",
    "PageClassifier",
    "PageFeatures",
    "PageResult",
    "PageType",
    "TableBackend",
    "ParsedPDF",
    "TextBackend",
    "Thresholds",
    "VisionBackend",
    "get_engine",
]
