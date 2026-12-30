"""Azure report research must not leave downloaded blobs behind (#2723).

``ResearchConductor.conduct_research`` downloaded every blob into a directory
created with ``tempfile.mkdtemp()`` by ``AzureDocumentLoader.load``. Nothing
removed that directory after ``DocumentLoader`` had read the files, so each
run (and each subtopic run of a detailed report) left a full copy of the
container in the system temp directory.

These tests drive the real ``conduct_research`` Azure branch with the real
``AzureDocumentLoader`` (against a stand-in ``azure.storage.blob`` module) and
the real ``DocumentLoader``, and assert that the download directory is gone
afterwards, including when loading fails or the run is cancelled.
"""

import asyncio
import importlib.util
import sys
import tempfile
import types
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import pytest

from gpt_researcher.skills import researcher as researcher_module
from gpt_researcher.skills.researcher import ResearchConductor


BLOBS = {
    "contracts/acme.txt": b"confidential " * 50,
    "notes.txt": b"internal " * 50,
}


class _Blob:
    def __init__(self, name):
        self.name = name


class _BlobDownload:
    def __init__(self, content):
        self._content = content

    def readall(self):
        return self._content


class _BlobClient:
    def __init__(self, content):
        self._content = content

    def download_blob(self):
        return _BlobDownload(self._content)


class _Container:
    def __init__(self, blobs):
        self._blobs = blobs

    def list_blobs(self):
        return [_Blob(name) for name in self._blobs]

    def get_blob_client(self, name):
        return _BlobClient(self._blobs[name])


class _FakeBlobServiceClient:
    container = None

    @classmethod
    def from_connection_string(cls, connection_string):
        return cls()

    def get_container_client(self, container_name):
        return type(self).container


def _load_azure_loader_module():
    """Load the real loader against a stand-in azure.storage.blob module."""
    azure = types.ModuleType("azure")
    storage = types.ModuleType("azure.storage")
    blob = types.ModuleType("azure.storage.blob")
    blob.BlobServiceClient = _FakeBlobServiceClient
    module_path = (
        Path(__file__).resolve().parents[1]
        / "gpt_researcher"
        / "document"
        / "azure_document_loader.py"
    )
    spec = importlib.util.spec_from_file_location(
        "gpt_researcher.document.azure_document_loader", module_path
    )
    module = importlib.util.module_from_spec(spec)
    stubs = {"azure": azure, "azure.storage": storage, "azure.storage.blob": blob}
    with patch.dict(sys.modules, stubs):
        spec.loader.exec_module(module)
    return module


@pytest.fixture
def azure_env(monkeypatch, tmp_path):
    """Point the Azure branch at fake blobs and route temp dirs into tmp_path."""
    monkeypatch.setitem(
        sys.modules,
        "gpt_researcher.document.azure_document_loader",
        _load_azure_loader_module(),
    )
    monkeypatch.setattr(_FakeBlobServiceClient, "container", _Container(BLOBS))
    monkeypatch.setenv("AZURE_CONTAINER_NAME", "docs")
    monkeypatch.setenv("AZURE_CONNECTION_STRING", "UseDevelopmentStorage=true")
    monkeypatch.setattr(tempfile, "tempdir", str(tmp_path))
    return tmp_path


def _conductor():
    researcher = SimpleNamespace(
        query="q",
        verbose=False,
        websocket=None,
        agent="agent",
        role="role",
        source_urls=None,
        document_urls=None,
        complement_source_urls=False,
        report_source="azure",
        cfg=SimpleNamespace(doc_path="docs", curate_sources=False),
        vector_store=None,
        prompt_family=None,
        retrievers=[],
        query_domains=[],
        headers={},
        parent_query="",
        context=None,
        get_costs=lambda: 0,
    )
    conductor = ResearchConductor(researcher)
    seen = {}

    async def search(query, scraped_data=None, query_domains=None):
        seen["documents"] = scraped_data
        return "context from azure documents"

    conductor._get_context_by_web_search = search
    return conductor, seen


@pytest.mark.asyncio
async def test_azure_downloads_are_removed_after_research(azure_env):
    conductor, seen = _conductor()

    context = await conductor.conduct_research()

    assert context == "context from azure documents"
    assert sorted(doc["raw_content"] for doc in seen["documents"]) == [
        "confidential " * 50,
        "internal " * 50,
    ]
    assert list(azure_env.iterdir()) == []


@pytest.mark.asyncio
async def test_azure_downloads_are_removed_when_loading_fails(azure_env, monkeypatch):
    monkeypatch.setattr(_FakeBlobServiceClient, "container", _Container({}))
    conductor, _ = _conductor()

    with pytest.raises(ValueError):
        await conductor.conduct_research()

    assert list(azure_env.iterdir()) == []


@pytest.mark.asyncio
async def test_azure_downloads_are_removed_when_a_blob_name_is_rejected(azure_env, monkeypatch):
    monkeypatch.setattr(
        _FakeBlobServiceClient,
        "container",
        _Container({"notes.txt": b"ok", "../escape.txt": b"nope"}),
    )
    conductor, _ = _conductor()

    with pytest.raises(ValueError):
        await conductor.conduct_research()

    assert list(azure_env.iterdir()) == []


class _FailingBlobClient:
    def download_blob(self):
        raise RuntimeError("download interrupted")


class _FailingContainer(_Container):
    def get_blob_client(self, name):
        if name == "broken.txt":
            return _FailingBlobClient()
        return super().get_blob_client(name)


@pytest.mark.asyncio
async def test_azure_downloads_are_removed_when_download_fails(azure_env, monkeypatch):
    monkeypatch.setattr(
        _FakeBlobServiceClient,
        "container",
        _FailingContainer({"notes.txt": b"ok", "broken.txt": b"boom"}),
    )
    conductor, _ = _conductor()

    with pytest.raises(RuntimeError, match="download interrupted"):
        await conductor.conduct_research()

    assert list(azure_env.iterdir()) == []


@pytest.mark.asyncio
async def test_azure_downloads_are_removed_when_research_is_cancelled(azure_env, monkeypatch):
    conductor, _ = _conductor()
    loading = asyncio.Event()

    class _BlockingDocumentLoader:
        def __init__(self, paths):
            self.paths = list(paths)

        async def load(self):
            assert all(Path(path).is_file() for path in self.paths)
            loading.set()
            await asyncio.Event().wait()

    monkeypatch.setattr(researcher_module, "DocumentLoader", _BlockingDocumentLoader)

    task = asyncio.ensure_future(conductor.conduct_research())
    await loading.wait()
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task

    assert list(azure_env.iterdir()) == []
