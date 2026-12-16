"""The OCR backend on its own (not registered in the engine yet).

Skipped when RapidOCR is not installed: uv sync --extra pdf-ocr
"""

import io

import pypdfium2 as pdfium
import pytest

from gpt_researcher.document.pdf import OcrBackend, PageType
from gpt_researcher.document.pdf.backends import availability as availability_module
from gpt_researcher.document.pdf.backends import ocr as ocr_module

from .cases import FIXTURES

pytest.importorskip("rapidocr")
pytest.importorskip("onnxruntime")

LINES = ["Quarterly revenue grew by 12 percent", "Operating costs fell in every region"]


def scanned_pdf(lines=LINES, extra_blank_page=False) -> bytes:
    """A PDF whose page is only a picture of text: no text layer, like a scan."""
    from PIL import Image, ImageDraw, ImageFont

    width, height = 1240, 1754  # A4 at 150 DPI
    picture = Image.new("RGB", (width, height), "white")
    draw = ImageDraw.Draw(picture)
    font = ImageFont.load_default(size=44)
    for i, line in enumerate(lines):
        draw.text((120, 200 + i * 90), line, fill="black", font=font)

    pdf = pdfium.PdfDocument.new()
    page = pdf.new_page(595, 842)
    image = pdfium.PdfImage.new(pdf)
    image.set_bitmap(pdfium.PdfBitmap.from_pil(picture))
    image.set_matrix(pdfium.PdfMatrix().scale(595, 842))
    page.insert_obj(image)
    page.gen_content()
    if extra_blank_page:
        pdf.new_page(595, 842)
    out = io.BytesIO()
    pdf.save(out)
    return out.getvalue()


@pytest.fixture(scope="module")
def backend():
    return OcrBackend()  # one instance: the models load once for the whole module


def test_is_available_when_rapidocr_is_installed(backend):
    assert backend.is_available()
    assert backend.handles == frozenset({PageType.SCANNED})


def test_is_not_available_without_rapidocr(monkeypatch):
    monkeypatch.setattr(availability_module.importlib.util, "find_spec", lambda name: None)

    assert not OcrBackend().is_available()


def test_reads_the_text_of_a_scanned_page(backend):
    [result] = backend.parse(scanned_pdf(), [0])

    assert result.index == 0
    assert result.backend == "ocr"
    assert result.content.splitlines() == LINES


def test_returns_one_result_per_requested_page_in_order(backend):
    results = backend.parse(scanned_pdf(extra_blank_page=True), [1, 0])

    assert [r.index for r in results] == [1, 0]
    assert results[0].content == ""  # the blank page
    assert "Quarterly revenue" in results[1].content


def test_a_page_that_fails_to_read_comes_back_empty(backend, monkeypatch):
    def broken(image):
        raise RuntimeError("onnxruntime failed")

    monkeypatch.setattr(backend, "_get_engine", lambda: broken)

    [result] = backend.parse(scanned_pdf(), [0])

    assert result.content == ""


def test_join_lines_orders_boxes_into_lines():
    box = lambda x, y, w=100, h=20: [[x, y], [x + w, y], [x + w, y + h], [x, y + h]]
    boxes = [
        (box(300, 52), "world"),  # same line as "Hello", slightly lower, to its right
        (box(10, 120), "Second line"),
        (box(10, 50), "Hello"),
    ]

    assert ocr_module.join_lines(boxes) == "Hello world\nSecond line"


def test_reads_the_generated_fixtures_scanned_page(backend):
    [fixture] = [f for f in FIXTURES if f.name.startswith("generated")]
    [result] = backend.parse(fixture.path.read_bytes(), list(fixture.pages_needing_ocr))
    assert "Quarterly revenue grew" in result.content
    assert "Operating costs fell" in result.content
