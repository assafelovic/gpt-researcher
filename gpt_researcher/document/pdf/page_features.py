"""Measures each page of a PDF cheaply, for the classifier.

One pass over the document with pypdfium2, under PDFIUM_LOCK: a few
milliseconds per page, no rendering and no parsing backend involved.
"""

import ctypes
import logging
import math
import re
import statistics

import pypdfium2 as pdfium
import pypdfium2.raw as pdfium_raw

from .models import PageFeatures
from .pdfium_utils import PDFIUM_LOCK

logger = logging.getLogger(__name__)

# A number as it appears in a table cell: 84.1, 16GB, 8K, 93.6/87.3, (12.3), 89.1†
_NUMERIC_TOKEN = re.compile(r"^[(\[]?[-+−]?\d[\d.,/]*[%a-zA-Z]{0,2}[)\]†*,;]*$")
_MIN_NUMBERS_PER_ROW = 3
_MIN_NUMERIC_SHARE = 0.5

# Font names, as embedded in the PDF (often with a subset prefix such as "ABCDEF+CMMI10").
_MATH_FONT = re.compile(
    r"CMMI|CMSY|CMEX|CMBSY|MSBM|MSAM|EUFM|EUSM|RSFS|STIX\w*Math|Cambria-?Math|LatinModernMath|LMMath|"
    r"XITSMath|AsanaMath|Symbol|MathematicalPi|MTSY|MTMI",
    re.IGNORECASE,
)
_MONO_FONT = re.compile(
    r"Mono|Courier|Consolas|Menlo|Inconsolata|CMTT|SFTT|LMMono|NimbusMon|SourceCode|FiraCode",
    re.IGNORECASE,
)

# Graphics coverage is estimated on a coarse grid, so overlapping drawings are not counted twice.
_GRID = 24
_MIN_GRAPHIC_SIZE = 3.0  # points: thinner shapes are rules and hairlines, not figures
_MAX_DRAWING_SHARE = 0.9  # a drawing covering nearly the whole page is a background or clip box


def measure_pages(pdf: bytes, page_count: int) -> list[PageFeatures | None]:
    """Measure pages 0..page_count-1. A page that cannot be measured gets None."""
    features: list[PageFeatures | None] = []
    with PDFIUM_LOCK:
        document = pdfium.PdfDocument(pdf)
        try:
            for index in range(page_count):
                try:
                    features.append(measure_page(document, index))
                except Exception as e:
                    logger.warning(f"Could not measure page {index + 1}: {e}")
                    features.append(None)
        finally:
            document.close()
    return features


def measure_page(document: pdfium.PdfDocument, index: int) -> PageFeatures:
    """Measure one page of an open document. Hold PDFIUM_LOCK while calling it."""
    page = document[index]
    try:
        textpage = page.get_textpage()
        try:
            text = textpage.get_text_bounded()
            objects = _measure_objects(page, textpage)
        finally:
            textpage.close()
        width, height = page.get_size()
        return PageFeatures(
            text_chars=len(re.sub(r"\s", "", text)),
            image_coverage=objects["image_coverage"],
            numeric_rows=count_numeric_rows(text),
            graphics_coverage=objects["graphics_coverage"],
            math_share=objects["math_share"],
            mono_share=objects["mono_share"],
            median_font_size=objects["median_font_size"],
            landscape=width > height,
            form_fields=_count_form_fields(page),
        )
    finally:
        page.close()


def _measure_objects(page: pdfium.PdfPage, textpage: pdfium.PdfTextPage) -> dict:
    """One walk over the page's objects: fonts of the text, and the area covered by images and drawings."""
    width, height = page.get_size()
    page_area = width * height or 1.0
    font_name = ctypes.create_string_buffer(256)
    chars = math_chars = mono_chars = 0
    sizes: list[tuple[float, int]] = []  # (font size, characters drawn at that size)
    image_area = 0.0
    cells: set[tuple[int, int]] = set()

    for obj in page.get_objects(max_depth=5):
        left, bottom, right, top = obj.get_bounds()
        if obj.type == pdfium_raw.FPDF_PAGEOBJ_TEXT:
            # FPDFTextObj_GetText returns the UTF-16 byte length, including the terminating NUL.
            n = pdfium_raw.FPDFTextObj_GetText(obj.raw, textpage.raw, None, 0) // 2 - 1
            if n <= 0:
                continue
            chars += n
            font = pdfium_raw.FPDFTextObj_GetFont(obj.raw)
            name = font_name.value.decode("latin-1", "replace") if pdfium_raw.FPDFFont_GetBaseFontName(font, font_name, 256) else ""
            if _MATH_FONT.search(name):
                math_chars += n
            if _MONO_FONT.search(name):
                mono_chars += n
            size = ctypes.c_float()
            if pdfium_raw.FPDFTextObj_GetFontSize(obj.raw, ctypes.byref(size)):
                _, _, c, d, _, _ = obj.get_matrix().get()
                sizes.append((size.value * (math.hypot(c, d) or 1.0), n))
        elif obj.type in (pdfium_raw.FPDF_PAGEOBJ_IMAGE, pdfium_raw.FPDF_PAGEOBJ_PATH):
            box_width = max(0.0, min(right, width) - max(left, 0.0))
            box_height = max(0.0, min(top, height) - max(bottom, 0.0))
            if obj.type == pdfium_raw.FPDF_PAGEOBJ_IMAGE:
                image_area += box_width * box_height
            elif box_width * box_height >= _MAX_DRAWING_SHARE * page_area:
                continue
            if box_width < _MIN_GRAPHIC_SIZE or box_height < _MIN_GRAPHIC_SIZE:
                continue
            for gx in range(max(0, int(left / width * _GRID)), min(_GRID, int(right / width * _GRID) + 1)):
                for gy in range(max(0, int(bottom / height * _GRID)), min(_GRID, int(top / height * _GRID) + 1)):
                    cells.add((gx, gy))

    return {
        "image_coverage": min(1.0, image_area / page_area),
        "graphics_coverage": len(cells) / _GRID**2,
        "math_share": math_chars / chars if chars else 0.0,
        "mono_share": mono_chars / chars if chars else 0.0,
        "median_font_size": _weighted_median(sizes),
    }


def _weighted_median(sizes: list[tuple[float, int]]) -> float:
    if not sizes:
        return 0.0
    total = sum(n for _, n in sizes)
    running = 0
    for size, n in sorted(sizes):
        running += n
        if running * 2 >= total:
            return round(size, 1)
    return round(statistics.median(size for size, _ in sizes), 1)


def _count_form_fields(page: pdfium.PdfPage) -> int:
    fields = 0
    for i in range(pdfium_raw.FPDFPage_GetAnnotCount(page.raw)):
        annotation = pdfium_raw.FPDFPage_GetAnnot(page.raw, i)
        try:
            if pdfium_raw.FPDFAnnot_GetSubtype(annotation) == pdfium_raw.FPDF_ANNOT_WIDGET:
                fields += 1
        finally:
            pdfium_raw.FPDFPage_CloseAnnot(annotation)
    return fields


def count_numeric_rows(text: str) -> int:
    """Count text lines that read as table rows (see is_numeric_row)."""
    return sum(1 for line in text.splitlines() if is_numeric_row(line))


def is_numeric_row(line: str) -> bool:
    """A line reads as a table row: at least 3 numbers, making up at least half its tokens."""
    tokens = line.split()
    numbers = sum(1 for token in tokens if _NUMERIC_TOKEN.match(token))
    return numbers >= _MIN_NUMBERS_PER_ROW and numbers / len(tokens) >= _MIN_NUMERIC_SHARE
