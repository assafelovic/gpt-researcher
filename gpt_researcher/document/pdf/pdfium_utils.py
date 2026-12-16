"""Shared helpers for PDFium (via pypdfium2).

PDFium is not thread-safe, and PDFs are parsed from scraper threads, so every
use of pypdfium2 in this package must hold PDFIUM_LOCK.
"""

import threading

PDFIUM_LOCK = threading.Lock()


def clean_pdfium_text(text: str) -> str:
    """Normalise line endings, and turn PDFium's line-break hyphen markers back into "-\\n"."""
    return (
        text.replace("\r\n", "\n")
        .replace("\r", "\n")
        .replace("\x02", "-\n")
        .replace("￾", "-\n")
    )
