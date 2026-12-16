"""Plain text extraction: the cheapest backend, with no layout analysis.

Reads each page's text layer with pypdfium2. If pypdfium2 fails, the same
pages are read again with pypdf, which skips a page it cannot read instead of
failing the whole batch.
"""

import contextlib
import io
import logging
from typing import Sequence

import pypdf
import pypdfium2 as pdfium

from ..deadline import out_of_time
from ..models import PageResult, PageType
from .availability import AVAILABLE, Availability
from ..pdfium_utils import PDFIUM_LOCK, clean_pdfium_text

logger = logging.getLogger(__name__)

# pypdf's default token cap per content stream rejects some long report pages.
_PYPDF_STREAM_WORK_LIMIT = 10_000_000


class TextBackend:
    name = "text"
    cost = 0
    handles = frozenset[PageType]({PageType.TEXT})
    max_workers = 1  # PDFium-bound: with threads, splitting made a 512-page book 25% slower; raise with a process pool
    page_limit = None
    timeout = 5.0  # seconds a page before giving up on it (milliseconds a page normally)

    def is_available(self) -> Availability:
        return AVAILABLE  # pypdfium2 and pypdf are core dependencies

    def parse(self, pdf: bytes, pages: Sequence[int]) -> list[PageResult]:
        try:
            texts = _extract_with_pdfium(pdf, pages)
        except Exception as e:
            logger.warning(f"pypdfium2 could not read pages {list[int](pages)}, falling back to pypdf: {e}")
            texts = _extract_with_pypdf(pdf, pages)
        return [PageResult(index=i, content=text, backend=self.name) for i, text in zip(pages, texts)]


def _extract_with_pdfium(pdf: bytes, pages: Sequence[int]) -> list[str]:
    texts = []
    with PDFIUM_LOCK:
        document = pdfium.PdfDocument(pdf)
        try:
            for index in pages:
                if out_of_time():  # over budget: the pages not read come back empty and move on
                    texts.append("")
                    continue
                page = document[index]
                textpage = page.get_textpage()
                try:
                    texts.append(clean_pdfium_text(textpage.get_text_bounded()))
                finally:
                    textpage.close()
                    page.close()
        finally:
            document.close()
    return texts


def _extract_with_pypdf(pdf: bytes, pages: Sequence[int]) -> list[str]:
    configure = getattr(pypdf, "apply_configuration", None)
    limits = (
        configure(stream_parsing_work_maximum_count=_PYPDF_STREAM_WORK_LIMIT)
        if configure
        else contextlib.nullcontext()
    )
    texts = []
    with limits:
        reader = pypdf.PdfReader(io.BytesIO(pdf))
        for index in pages:
            if out_of_time():
                texts.append("")
                continue
            try:
                texts.append(reader.pages[index].extract_text() or "")
            except Exception as e:
                logger.warning(f"pypdf could not read page {index + 1}: {e}")
                texts.append("")
    return texts
