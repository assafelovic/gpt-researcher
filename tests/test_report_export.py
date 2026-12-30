"""PDF/DOCX export treats report text as untrusted content."""

import base64
from io import BytesIO
from pathlib import Path

import pytest
from docx import Document
from PIL import Image

from gpt_researcher.utils import report_export
from gpt_researcher.utils.report_export import (
    load_report_image,
    markdown_to_html,
    render_docx,
    render_pdf,
)
from gpt_researcher.utils.url_security import UnsafeURLError

try:
    import weasyprint  # noqa: F401
except (ImportError, OSError):
    weasyprint = None

needs_weasyprint = pytest.mark.skipif(
    weasyprint is None, reason="WeasyPrint native libraries unavailable"
)


def image_bytes(fmt="PNG", size=(8, 8)):
    buffer = BytesIO()
    Image.new("RGB", size, "red").save(buffer, format=fmt)
    return buffer.getvalue()


@pytest.fixture
def outputs(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    images = tmp_path / "outputs" / "images"
    images.mkdir(parents=True)
    (images / "chart.png").write_bytes(image_bytes())
    (tmp_path / "secret.txt").write_text("SECRET", encoding="utf-8")
    (tmp_path / "secret.png").write_bytes(image_bytes())
    (tmp_path / "outputs" / "run.json").write_text("{}", encoding="utf-8")
    return tmp_path


@pytest.fixture
def requested(monkeypatch):
    urls = []

    def record(url, **kwargs):
        urls.append(url)
        raise AssertionError(f"unexpected request: {url}")

    monkeypatch.setattr(report_export.requests, "get", record)
    return urls


def pdf_text(path):
    from pypdf import PdfReader

    reader = PdfReader(path)
    return "\n".join(page.extract_text() for page in reader.pages), reader


def test_generated_images_load_from_outputs(outputs):
    content, content_type = load_report_image("/outputs/images/chart.png")
    assert content_type == "image/png"
    assert content == (outputs / "outputs/images/chart.png").read_bytes()


@pytest.mark.parametrize(
    "url",
    [
        "/etc/passwd",
        "secret.png",
        "/outputs/../secret.png",
        "/outputs/%2e%2e/secret.png",
        "/outputs/run.json",
        "file:///etc/passwd",
        "ftp://example.com/a.png",
        "http://127.0.0.1/a.png",
        "http://169.254.169.254/latest/meta-data/",
        "data:text/html,hello",
        "data:application/postscript,%25!PS",
    ],
)
def test_loader_rejects_everything_but_report_images(outputs, requested, url):
    with pytest.raises(UnsafeURLError):
        load_report_image(url)
    assert requested == []


def test_loader_rejects_symlinks_out_of_outputs(outputs):
    (outputs / "outputs/images/link.png").symlink_to(outputs / "secret.png")
    with pytest.raises(UnsafeURLError):
        load_report_image("/outputs/images/link.png")


class FakeResponse:
    def __init__(self, content_type, chunks):
        self.headers = {"Content-Type": content_type}
        self.chunks = chunks

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def raise_for_status(self):
        pass

    def iter_content(self, size):
        yield from self.chunks


@pytest.mark.parametrize(
    "response, error",
    [
        (FakeResponse("text/html", [b"<html>"]), UnsafeURLError),
        (FakeResponse("application/postscript", [b"%!PS"]), UnsafeURLError),
        (FakeResponse("image/png", [b"x" * 1024] * 11), ValueError),
    ],
)
def test_remote_images_are_checked_and_capped(monkeypatch, response, error):
    monkeypatch.setattr(report_export, "MAX_IMAGE_BYTES", 10 * 1024)
    monkeypatch.setattr(report_export, "validate_url", lambda url: url)
    monkeypatch.setattr(report_export.requests, "get", lambda url, **kwargs: response)
    with pytest.raises(error):
        load_report_image("https://example.com/a.png")


def test_remote_images_validate_redirects(monkeypatch):
    seen = {}
    monkeypatch.setattr(report_export, "validate_url", lambda url: url)

    def get(url, **kwargs):
        seen.update(kwargs)
        return FakeResponse("image/png; charset=binary", [b"png"])

    monkeypatch.setattr(report_export.requests, "get", get)
    assert load_report_image("https://example.com/a.png") == (b"png", "image/png")
    assert seen["hooks"] == {"response": report_export.validate_redirect_hook}


def test_markdown_covers_report_formatting():
    html = markdown_to_html(
        "Intro:\n- a\n  - nested\n\n|h|k|\n|-|-|\n|x|y|\n\nhttps://example.com/a_b_c\n"
    )
    assert "<table>" in html
    assert html.count("<ul>") == 2
    assert '<a href="https://example.com/a_b_c">' in html


@needs_weasyprint
def test_pdf_does_not_evaluate_template_syntax(outputs):
    render_pdf("Sum {{ 7 * 191 }} and A{{Collect data}} {% raw %}", "outputs/r.pdf")
    text, _ = pdf_text("outputs/r.pdf")
    assert "{{ 7 * 191 }}" in text
    assert "A{{Collect data}}" in text
    assert "1337" not in text


@needs_weasyprint
def test_pdf_does_not_embed_local_files_or_call_internal_hosts(outputs, requested):
    secret = (outputs / "secret.txt").as_uri()
    render_pdf(
        f'# Report\n\n<link rel="attachment" href="{secret}">\n\n'
        f'<a rel="attachment" href="{secret}">x</a>\n\n'
        '<link rel="stylesheet" href="http://127.0.0.1:9/a.css">\n\n'
        '<img src="http://127.0.0.1:9/a.png">\n\nBody text',
        "outputs/r.pdf",
    )
    text, reader = pdf_text("outputs/r.pdf")
    assert "Body text" in text
    assert not reader.attachments
    assert requested == []


@needs_weasyprint
def test_pdf_embeds_generated_images_and_keeps_code_literal(outputs):
    render_pdf(
        "![chart](/outputs/images/chart.png)\n\n`![x](/outputs/images/chart.png)`",
        "outputs/r.pdf",
    )
    text, reader = pdf_text("outputs/r.pdf")
    assert len(reader.pages[0].images) == 1
    assert "![x](/outputs/images/chart.png)" in text


def test_docx_embeds_generated_images_within_the_page(outputs):
    (outputs / "outputs/images/wide.png").write_bytes(image_bytes(size=(4000, 1000)))
    render_docx("![wide](/outputs/images/wide.png)\n\nBody", "outputs/r.docx")
    document = Document("outputs/r.docx")
    section = document.sections[0]
    (shape,) = document.inline_shapes
    assert shape.width <= section.page_width - section.left_margin - section.right_margin
    assert abs(shape.width / shape.height - 4) < 0.01


def numbered_items(path):
    """Return the numbered paragraphs with their numbers, counted per list definition."""
    document = Document(path)
    numbering = document.part.numbering_part.element
    counts, items = {}, []
    for paragraph in document.paragraphs:
        if paragraph.style.name != "List Number":
            continue
        properties = paragraph._p.pPr.numPr
        if properties is None:
            properties = paragraph.style.element.pPr.numPr
        list_id = numbering.num_having_numId(properties.numId.val).abstractNumId.val
        start = numbering.xpath(f'w:abstractNum[@w:abstractNumId="{list_id}"]/w:lvl/w:start/@w:val')[0]
        counts[list_id] = counts.get(list_id, int(start) - 1) + 1
        items.append(f"{counts[list_id]}. {paragraph.text}")
    return items


def test_docx_numbers_each_list_like_the_report(outputs):
    items = [
        "1. Cheaper cells [2]", "2. Overcapacity [1]",
        "1. Compare", "1. price", "2. warranty", "3. size", "2. Sign",
        "7. Seventh",
        "1. BloombergNEF. Battery price survey.", "2. USGS. Lithium.",
    ]
    report = """## Drivers

{}
{}

## Steps

{}
   {}
   {}
   {}
{}

## Ranking

{}

## References

{}
{}
"""
    render_docx(report.format(*items), "outputs/r.docx")
    assert numbered_items("outputs/r.docx") == items
    levels = Document("outputs/r.docx").element.body.xpath(".//w:numPr/w:ilvl/@w:val")
    assert levels == ["0"] * len(items)


def test_docx_accepts_an_invalid_list_start(outputs):
    render_docx('<ol start="one"><li>First</li></ol>', "outputs/r.docx")
    assert numbered_items("outputs/r.docx") == ["1. First"]


def test_docx_converts_webp(outputs):
    uri = "data:image/webp;base64," + base64.b64encode(image_bytes("WEBP")).decode()
    render_docx(f"![w]({uri})", "outputs/r.docx")
    assert len(Document("outputs/r.docx").inline_shapes) == 1


def test_docx_replaces_blocked_images_and_keeps_the_report(outputs, requested):
    render_docx(
        f"![local]({outputs / 'secret.png'})\n\n![internal](http://127.0.0.1:9/a.png)\n\nBody",
        "outputs/r.docx",
    )
    document = Document("outputs/r.docx")
    text = "\n".join(p.text for p in document.paragraphs)
    assert len(document.inline_shapes) == 0
    assert "[image: local]" in text and "[image: internal]" in text and "Body" in text
    assert requested == []


@needs_weasyprint
@pytest.mark.asyncio
async def test_multi_agent_writer_produces_a_pdf(outputs):
    from multi_agents.agents.utils.file_formats import write_md_to_pdf

    path = await write_md_to_pdf("# Report\n\nBody", "outputs")
    assert path
    assert "Body" in pdf_text(path)[0]
