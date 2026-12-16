"""Integration tests: every PDF in tests/pdf/fixtures/ through every flow that parses PDFs.

Each test drives a real entry point (PDFEngine, PDFLoader, PDFScraper, Scraper,
DocumentLoader, OnlineDocumentLoader) end to end with a real PDF. Only the network
is faked, so the suite runs offline (it passes with GPTR_BLOCK_NETWORK=1).

Add a PDF to the fixtures folder and it runs through all of these; add an entry
a <name>.expected.json next to it to also check its title or specific text.

Scanned pages are read by the OCR backend when RapidOCR is installed. Without
it, those cases are marked NEEDS_OCR, xfail(strict=True): they fail by design,
and an unexpected pass is reported as a failure.
"""

import glob
import os
import shutil
import tempfile

import pytest

import gpt_researcher.document.online_document as online_document_module
import gpt_researcher.scraper.scraper as scraper_module
from gpt_researcher.document import DocumentLoader, OnlineDocumentLoader
from gpt_researcher.document.pdf import get_engine
from gpt_researcher.document.pdf_loader import PDFLoader
from gpt_researcher.scraper import PDFScraper, Scraper
from gpt_researcher.scraper.pdf.pdf import _fallback_title
from gpt_researcher.utils.workers import WorkerPool

from .cases import FIXTURES, FakeAiohttpSession, FakeStreamingResponse, cases, known

LOADER_METADATA_KEYS = {"source", "file_path", "total_pages", "title", "author", "page", "parser"}


@pytest.fixture
def offline_url_checks(monkeypatch):
    """The SSRF guard resolves hostnames (DNS); these tests use made-up hosts, so skip it."""
    monkeypatch.setattr(scraper_module, "validate_url", lambda url, **kwargs: url)
    monkeypatch.setattr(online_document_module, "validate_url", lambda url, **kwargs: url)


def _joined_text(fixture) -> str:
    return "\n".join(d.page_content for d in PDFLoader(fixture.path).load())


def _temp_pdfs() -> set[str]:
    return set(glob.glob(os.path.join(tempfile.gettempdir(), "*.pdf")))


# --- PDFEngine and PDFLoader ---------------------------------------------------------------------


@pytest.mark.parametrize("fixture", cases())
def test_engine_parses_every_page_in_order(fixture):
    parsed = get_engine().parse(fixture.path.read_bytes(), source=f"https://example.com/{fixture.name}")

    assert parsed.source == f"https://example.com/{fixture.name}"
    assert parsed.info.page_count == fixture.page_count
    assert [page.index for page in parsed.pages] == list(range(fixture.page_count))
    assert all(page.backend for page in parsed.pages)


@pytest.mark.parametrize("fixture", cases())
def test_loader_returns_one_document_per_page_with_metadata(fixture):
    docs = PDFLoader(fixture.path).load()

    assert [d.metadata["page"] for d in docs] == list(range(fixture.page_count))
    for doc in docs:
        assert LOADER_METADATA_KEYS <= doc.metadata.keys()
        assert doc.metadata["source"] == str(fixture.path)
        assert doc.metadata["total_pages"] == fixture.page_count


@pytest.mark.parametrize("fixture", cases())
def test_loader_copies_metadata_into_every_page(fixture):
    docs = PDFLoader(fixture.path, metadata={"origin": "online", "link": "https://example.com/doc.pdf"}).load()

    assert all(d.metadata["origin"] == "online" for d in docs)
    assert all(d.metadata["link"] == "https://example.com/doc.pdf" for d in docs)


@pytest.mark.parametrize("fixture", cases(select=lambda f: f.text_page_count > 0))
def test_loader_reads_every_page_that_has_a_text_layer(fixture):
    docs = PDFLoader(fixture.path).load()

    empty = [d.metadata["page"] for d in docs if not d.page_content.strip()]
    assert empty == list(fixture.pages_left_empty)


@pytest.mark.parametrize(
    "fixture",
    cases(select=lambda f: bool(f.pages_needing_ocr), expect_failure=lambda f: True),
)
def test_loader_reads_text_from_scanned_pages(fixture):
    docs = PDFLoader(fixture.path).load()

    assert all(docs[i].page_content.strip() for i in fixture.pages_needing_ocr)


@pytest.mark.parametrize("fixture", cases(select=lambda f: known(f).title is not None))
def test_loader_reads_the_known_title(fixture):
    docs = PDFLoader(fixture.path).load()

    assert docs[0].metadata["title"] == known(fixture).title


@pytest.mark.parametrize("fixture", cases(select=lambda f: bool(known(f).phrases)))
def test_loader_reads_the_known_text(fixture):
    docs = PDFLoader(fixture.path).load()

    for page, phrase in known(fixture).phrases.items():
        assert phrase in docs[page].page_content, f"page {page} is missing {phrase!r}"


# --- Planning --------------------------------------------------------------------------------------


@pytest.mark.parametrize("fixture", cases())
def test_engine_plans_every_page_with_its_type_and_reason(fixture):
    engine = get_engine()
    pdf = fixture.path.read_bytes()

    plans = engine._plan(pdf, fixture.page_count)

    assert [p.index for p in plans] == list(range(fixture.page_count))
    assert all(p.reason for p in plans)
    assert all(engine.registry.get(p.backend) for p in plans)


# --- Route A: web research (PDFScraper, Scraper) ------------------------------------------------


@pytest.mark.parametrize("fixture", cases())
def test_pdf_scraper_reads_a_local_pdf(fixture):
    content, images, title = PDFScraper(str(fixture.path)).scrape()

    assert content == _joined_text(fixture)
    assert images == []
    assert title == (known(fixture).title or _fallback_title(str(fixture.path)))


@pytest.mark.parametrize("fixture", cases())
def test_pdf_scraper_downloads_parses_and_cleans_up(fixture, monkeypatch):
    body = fixture.path.read_bytes()
    monkeypatch.setattr("gpt_researcher.scraper.pdf.pdf.requests.get", lambda *a, **kw: FakeStreamingResponse(body))
    url = f"https://example.com/papers/{fixture.name}"
    before = _temp_pdfs()

    content, images, title = PDFScraper(url).scrape()

    assert content == _joined_text(fixture)
    assert title == (known(fixture).title or _fallback_title(url))
    assert _temp_pdfs() == before


@pytest.mark.parametrize("fixture", cases(expect_failure=lambda f: not f.has_text))
async def test_research_scraping_step_returns_the_pdf_text(fixture, monkeypatch, offline_url_checks):
    # A PDF with no text at all is dropped today as "Content too short or empty".
    url = f"https://example.com/papers/{fixture.name}"
    body = fixture.path.read_bytes()
    scraper = Scraper([url], user_agent="test", scraper="bs", worker_pool=WorkerPool(2))
    monkeypatch.setattr(scraper.session, "get", lambda *a, **kw: FakeStreamingResponse(body))

    results = await scraper.run()

    assert len(results) == 1
    assert results[0]["url"] == url
    assert results[0]["raw_content"] == _joined_text(fixture)


# --- Route B: the user's own documents (DocumentLoader, OnlineDocumentLoader) -------------------


@pytest.mark.skipif(not any(f.has_text for f in FIXTURES), reason="no PDF fixtures with text")
async def test_document_loader_returns_one_entry_per_page_with_text(tmp_path):
    folder = tmp_path / "my-docs"
    folder.mkdir()
    for fixture in FIXTURES:
        shutil.copy(fixture.path, folder / fixture.name)

    entries = await DocumentLoader(str(folder)).load()

    counts = {f.name: sum(1 for e in entries if e["url"] == f.name) for f in FIXTURES}
    assert counts == {f.name: f.text_page_count for f in FIXTURES}


@pytest.mark.parametrize("fixture", cases(select=lambda f: f.has_text))
async def test_online_document_loader_downloads_and_parses(fixture, monkeypatch, offline_url_checks):
    body = fixture.path.read_bytes()
    monkeypatch.setattr(online_document_module.aiohttp, "ClientSession", lambda: FakeAiohttpSession(body))
    url = f"https://example.com/docs/{fixture.name}"

    entries = await OnlineDocumentLoader([url]).load()

    assert len(entries) == fixture.text_page_count
    assert all(e["url"] == url for e in entries)
