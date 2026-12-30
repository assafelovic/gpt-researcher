"""Regression test for OnlineDocumentLoader._get_extension case handling."""

import asyncio
from contextlib import asynccontextmanager
from functools import partial
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import pytest
from langchain_core.documents import Document

from gpt_researcher.document.online_document import OnlineDocumentLoader
from gpt_researcher.document import online_document


class _PageWithoutMetadata:
    """Page object whose loader attached no ``metadata`` attribute at all."""

    page_content = "body"


def test_downloaded_document_cites_original_url(tmp_path, monkeypatch):
    url = "https://example.com/research-notes.txt"

    async def iter_chunked(size):
        yield b"Research evidence"

    response = SimpleNamespace(
        status=200, content=SimpleNamespace(iter_chunked=iter_chunked)
    )

    @asynccontextmanager
    async def response_context():
        yield response

    session = MagicMock()
    session.get.return_value = response_context()

    @asynccontextmanager
    async def session_context():
        yield session

    monkeypatch.setattr(online_document.aiohttp, "ClientSession", session_context)
    monkeypatch.setattr(online_document, "validate_url", lambda value: None)
    monkeypatch.setattr(
        online_document.tempfile,
        "NamedTemporaryFile",
        partial(online_document.tempfile.NamedTemporaryFile, dir=tmp_path),
    )

    docs = asyncio.run(OnlineDocumentLoader([url]).load())

    assert docs == [{"raw_content": "Research evidence", "url": url}]
    assert not list(tmp_path.iterdir())


@pytest.mark.parametrize(
    ("url", "target"),
    [
        ("https://example.com/download", "/notes.TXT?download=1#section"),
        ("https://example.com/download", "https://cdn.example.com/notes.txt"),
        ("https://example.com/notes.txt", "/download"),
        ("https://example.com/notes.txt", "/download.php?id=7"),
    ],
)
def test_redirected_document_uses_available_extension(tmp_path, monkeypatch, url, target):
    requests = []

    class Response:
        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            pass

        @property
        def content(self):
            return self

        async def iter_chunked(self, size):
            yield b"Research evidence"

    class Session(Response):
        def get(self, current_url, **kwargs):
            requests.append(current_url)
            assert kwargs["allow_redirects"] is False
            response = Response()
            response.status = 302 if len(requests) == 1 else 200
            response.headers = {"Location": target}
            return response

    monkeypatch.setattr(online_document.aiohttp, "ClientSession", Session)
    validated = []
    monkeypatch.setattr(online_document, "validate_url", validated.append)
    monkeypatch.setattr(
        online_document.tempfile,
        "NamedTemporaryFile",
        partial(online_document.tempfile.NamedTemporaryFile, dir=tmp_path),
    )

    docs = asyncio.run(OnlineDocumentLoader([url]).load())

    assert docs == [{"raw_content": "Research evidence", "url": url}]
    assert validated == requests
    assert len(requests) == 2
    assert not list(tmp_path.iterdir())


def _load(pages):
    """Run the real ``OnlineDocumentLoader.load()`` over the given pages."""
    loader = OnlineDocumentLoader(["https://x.com/report.pdf"])

    async def fake_download_and_process(url):
        return pages

    async def run():
        with patch.object(
            loader, "_download_and_process", side_effect=fake_download_and_process
        ):
            return await loader.load()

    return asyncio.run(run())


def test_get_extension_lowercases_uppercase_suffix():
    # Loader dict keys are lower-case ("pdf", "docx"); an upper-case URL
    # extension must be normalised so the right loader is selected instead
    # of silently falling through to the unsupported branch.
    assert OnlineDocumentLoader._get_extension("https://x.com/report.PDF") == ".pdf"
    assert OnlineDocumentLoader._get_extension("https://x.com/doc.DOCX") == ".docx"


def test_get_extension_strips_query_string():
    # Signed CDN/S3 URLs carry a query string after the real extension.
    assert (
        OnlineDocumentLoader._get_extension("https://x.com/report.PDF?sig=abc&t=1")
        == ".pdf"
    )
    assert OnlineDocumentLoader._get_extension("https://x.com/a.pdf") == ".pdf"


def test_get_extension_no_extension():
    assert OnlineDocumentLoader._get_extension("https://x.com/page") == ""


@pytest.mark.parametrize(
    ("url", "extension"),
    [
        ("https://example.com/report.PDF#page=2", ".pdf"),
        ("https://example.com/notes.txt#section", ".txt"),
        ("https://example.com/report.pdf#section?download=1", ".pdf"),
        ("https://example.com/report.PDF?signature=abc#page=2", ".pdf"),
        ("https://example.com/page#attachment.pdf", ""),
        ("https://example.com", ""),
        ("https://example.com/#attachment.pdf", ""),
    ],
)
def test_get_extension_uses_only_url_path(url, extension):
    assert OnlineDocumentLoader._get_extension(url) == extension


@pytest.mark.parametrize("fragment", ["", "#section", "#section?download=1"])
def test_text_document_with_fragment_is_loaded_and_cleaned_up(tmp_path, fragment):
    loader = OnlineDocumentLoader([])
    extension = loader._get_extension("https://example.com/notes.txt" + fragment)
    path = tmp_path / ("download" + extension)
    path.write_text("Research evidence", encoding="utf-8")

    pages = asyncio.run(loader._load_document(str(path), extension.lstrip(".")))

    assert [page.page_content for page in pages] == ["Research evidence"]
    assert not path.exists()


def test_load_missing_source_uses_empty_url():
    # Loaders occasionally omit metadata["source"] (custom loaders, some HTML
    # partitions). The url must stay a string -- DocumentLoader (local docs)
    # already falls back this way, and `None` reaches the research context
    # verbatim as "Source: None".
    docs = _load([
        Document(page_content="body", metadata={}),
        Document(page_content="with source", metadata={"source": "/tmp/r/report.pdf"}),
    ])
    assert docs[0]["url"] == ""
    assert docs[1]["url"] == "/tmp/r/report.pdf"


def test_load_without_metadata_attribute_uses_empty_url():
    # A page object lacking `metadata` entirely used to abort the whole load.
    docs = _load([_PageWithoutMetadata()])
    assert docs == [{"raw_content": "body", "url": ""}]


def test_load_falls_back_to_file_path():
    docs = _load([Document(page_content="body", metadata={"file_path": "/tmp/r/doc.pdf"})])
    assert docs[0]["url"] == "/tmp/r/doc.pdf"


@pytest.mark.parametrize(
    ("extension", "loader_name"),
    [("html", "HTMLLoader"), ("htm", "HTMLLoader"), ("epub", "UnstructuredEPubLoader")],
)
def test_online_loader_reads_types_local_documents_support(
    tmp_path, monkeypatch, extension, loader_name
):
    page = Document(page_content="body")
    fake = MagicMock()
    fake.return_value.load.return_value = [page]
    monkeypatch.setattr(online_document, loader_name, fake)
    path = tmp_path / f"page.{extension}"
    path.write_text("<p>body</p>")

    pages = asyncio.run(OnlineDocumentLoader([])._load_document(str(path), extension))

    assert pages == [page]
    assert not path.exists()
