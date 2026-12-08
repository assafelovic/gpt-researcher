"""OCR: reads the text of pages that have no text layer (scans), from a rendered image.

Each page is rendered with pypdfium2 and read with RapidOCR (Apache-2.0, models
bundled in the package, runs offline on onnxruntime, no system binary needed).
RapidOCR is optional: when it is not installed, is_available() is False.

    uv sync --extra pdf-ocr     (or: pip install "gpt-researcher[pdf-ocr]")
"""

import logging
import threading
from typing import Sequence

import pypdfium2 as pdfium

from ..deadline import out_of_time
from ..models import PageResult, PageType
from .availability import Availability, require_packages
from ..pdfium_utils import PDFIUM_LOCK

logger = logging.getLogger(__name__)


class OcrBackend:
    name = "ocr"
    cost = 2  # seconds per page, versus milliseconds for text extraction
    handles = frozenset({PageType.SCANNED})
    max_workers = 1  # recognition already uses every core; measured: more workers barely help
    page_limit = None
    timeout = 30.0  # seconds a page before giving up on it (about 1.5 s a page normally)

    def __init__(self, dpi: int = 200, min_score: float = 0.5):
        """dpi: render resolution (higher reads small print better, but is slower).
        min_score: recognised lines below this confidence (0 to 1) are dropped."""
        self.dpi = dpi
        self.min_score = min_score
        self._engine = None
        self._engine_lock = threading.Lock()

    def is_available(self) -> Availability:
        return require_packages("rapidocr", "onnxruntime", install="uv sync --extra pdf-ocr")

    def parse(self, pdf: bytes, pages: Sequence[int]) -> list[PageResult]:
        results = []
        with PDFIUM_LOCK:
            document = pdfium.PdfDocument(pdf)
        try:
            for index in pages:
                if out_of_time():  # over budget: the pages not read come back empty and move on
                    results.append(PageResult(index=index, content="", backend=self.name))
                    continue
                # Render under the lock (PDFium is not thread-safe); recognise outside it.
                with PDFIUM_LOCK:
                    image = _render(document, index, self.dpi)
                results.append(PageResult(index=index, content=self._recognise(image, index), backend=self.name))
        finally:
            with PDFIUM_LOCK:
                document.close()
        return results

    def _recognise(self, image, index: int) -> str:
        try:
            output = self._get_engine()(image)
        except Exception as e:
            logger.warning(f"OCR failed on page {index + 1}: {e}")
            return ""
        if not output.txts:
            return ""
        lines = [
            (box, text)
            for box, text, score in zip(output.boxes, output.txts, output.scores)
            if score >= self.min_score and text.strip()
        ]
        return join_lines(lines)

    def _get_engine(self):
        """RapidOCR loads its models once, on first use, shared by every thread."""
        with self._engine_lock:
            if self._engine is None:
                from rapidocr import RapidOCR

                self._engine = RapidOCR(params={"Global.log_level": "warning"})
            return self._engine


def _render(document: pdfium.PdfDocument, index: int, dpi: int):
    page = document[index]
    try:
        return page.render(scale=dpi / 72).to_numpy()
    finally:
        page.close()


def join_lines(boxes_and_texts) -> str:
    """Put recognised text boxes in reading order: boxes on the same visual line are
    joined left to right with a space, lines top to bottom with a newline.

    Each box is 4 corner points [[x, y], ...] in image pixels (y grows downward).
    """
    items = []
    for box, text in boxes_and_texts:
        ys = [point[1] for point in box]
        items.append((min(ys), max(ys), min(point[0] for point in box), text))
    items.sort(key=lambda item: (item[0] + item[1]) / 2)

    lines: list[list[tuple]] = []
    for top, bottom, left, text in items:
        centre = (top + bottom) / 2
        if lines:
            last_top = min(i[0] for i in lines[-1])
            last_bottom = max(i[1] for i in lines[-1])
            if last_top <= centre <= last_bottom:  # vertically inside the current line
                lines[-1].append((top, bottom, left, text))
                continue
        lines.append([(top, bottom, left, text)])
    return "\n".join(" ".join(text for _, _, _, text in sorted(line, key=lambda i: i[2])) for line in lines)
