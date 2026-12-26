"""Offline regression tests for bounded PDF / online-document downloads."""

import asyncio
import tempfile
from unittest.mock import MagicMock

from gpt_researcher.document import online_document as online_mod
from gpt_researcher.document.online_document import OnlineDocumentLoader
from gpt_researcher.scraper.pdf import pdf as pdf_mod
from gpt_researcher.scraper.pdf.pdf import PDFScraper


class _StreamingResponse:
    def __init__(self, chunks):
        self._chunks = chunks
        self.closed = False

    def raise_for_status(self):
        pass

    def close(self):
        self.closed = True

    def iter_content(self, chunk_size=8192):
        yield from self._chunks


def test_oversized_pdf_is_skipped(monkeypatch, tmp_path):
    monkeypatch.setattr(pdf_mod, "MAX_CONTENT_BYTES", 100)
    session = MagicMock()
    response = _StreamingResponse([b"x" * 60, b"x" * 60])
    session.get.return_value = response
    monkeypatch.setattr(tempfile, "tempdir", str(tmp_path))

    result = PDFScraper("https://example.com/huge.pdf", session).scrape()

    assert result == ("", [], "")
    assert response.closed
    assert not list(tmp_path.iterdir())


def test_pdf_at_cap_is_loaded(monkeypatch):
    monkeypatch.setattr(pdf_mod, "MAX_CONTENT_BYTES", 100)
    page = MagicMock()
    page.page_content = "hello"
    page.metadata = {"title": "Doc"}
    loader = MagicMock()
    loader.load.return_value = [page]
    monkeypatch.setattr(pdf_mod, "PDFLoader", lambda path: loader)
    session = MagicMock()
    session.get.return_value = _StreamingResponse([b"x" * 100])

    content, images, title = PDFScraper("https://example.com/doc.pdf", session).scrape()

    assert (content, images, title) == ("hello", [], "Doc")


class _FakeContent:
    def __init__(self, chunks):
        self._chunks = chunks

    async def iter_chunked(self, size):
        for chunk in self._chunks:
            yield chunk


class _FakeResponse:
    status = 200
    headers = {}

    def __init__(self, chunks):
        self.content = _FakeContent(chunks)

    async def __aenter__(self):
        return self

    async def __aexit__(self, *args):
        return False


class _FakeSession:
    def __init__(self, chunks):
        self._chunks = chunks

    async def __aenter__(self):
        return self

    async def __aexit__(self, *args):
        return False

    def get(self, url, headers=None, timeout=None, allow_redirects=None):
        return _FakeResponse(self._chunks)


def test_oversized_online_document_is_skipped(monkeypatch):
    monkeypatch.setattr(online_mod, "MAX_CONTENT_BYTES", 100)
    monkeypatch.setattr(
        online_mod.aiohttp, "ClientSession", lambda: _FakeSession([b"x" * 60, b"x" * 60])
    )
    monkeypatch.setattr(online_mod, "validate_url", lambda url: None)

    loader = OnlineDocumentLoader(["https://example.com/doc.txt"])
    result = asyncio.run(loader._download_and_process("https://example.com/doc.txt"))

    assert result == []
