import importlib.util
import sys
import tempfile
import types
import unittest
from pathlib import Path
from unittest.mock import patch


class _FakeBlobServiceClient:
    @classmethod
    def from_connection_string(cls, connection_string):
        return cls()

    def get_container_client(self, container_name):
        return None


azure_module = types.ModuleType("azure")
azure_storage_module = types.ModuleType("azure.storage")
azure_blob_module = types.ModuleType("azure.storage.blob")
azure_blob_module.BlobServiceClient = _FakeBlobServiceClient

module_path = Path(__file__).resolve().parents[1] / "gpt_researcher" / "document" / "azure_document_loader.py"
spec = importlib.util.spec_from_file_location("azure_document_loader", module_path)
azure_document_loader = importlib.util.module_from_spec(spec)
# Only the load needs the stubs; don't leave them behind for later tests.
stubs = (azure_module, azure_storage_module, azure_blob_module)
with patch.dict(sys.modules, {m.__name__: m for m in stubs}):
    spec.loader.exec_module(azure_document_loader)
AzureDocumentLoader = azure_document_loader.AzureDocumentLoader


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


class TestAzureDocumentLoader(unittest.IsolatedAsyncioTestCase):
    async def test_load_creates_parent_directories_for_virtual_blob_paths(self):
        loader = AzureDocumentLoader.__new__(AzureDocumentLoader)
        loader.container = _Container({"reports/2026/summary.txt": b"hello"})

        file_paths = await loader.load()

        self.assertEqual(len(file_paths), 1)
        downloaded_file = Path(file_paths[0])
        self.assertEqual(downloaded_file.name, "summary.txt")
        self.assertEqual(downloaded_file.read_bytes(), b"hello")
        self.assertIn("reports", downloaded_file.parts)
        self.assertIn("2026", downloaded_file.parts)

    async def test_azure_citations_disambiguate_only_files_with_the_same_name(self):
        from gpt_researcher.document.document import DocumentLoader

        loader = AzureDocumentLoader.__new__(AzureDocumentLoader)
        loader.container = _Container({
            "north/notes.txt": b"North",
            "south/notes.txt": b"South",
            "south/summary.txt": b"Summary",
            "north/summary.txt": b"",
        })

        with tempfile.TemporaryDirectory() as directory:
            with patch.object(azure_document_loader.tempfile, "mkdtemp", return_value=directory):
                paths, root = await loader.load_with_root()
            docs = await DocumentLoader(paths).load(source_root=root)
            self.assertEqual(
                [(doc["url"], doc["raw_content"]) for doc in docs],
                [("north/notes.txt", "North"), ("south/notes.txt", "South"), ("summary.txt", "Summary")],
            )

    async def test_azure_source_is_shared_by_all_pages_of_a_file(self):
        from gpt_researcher.document.document import DocumentLoader

        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            paths = [root / "report.pdf", root / "archive" / "report.pdf"]
            for path in paths:
                path.parent.mkdir(exist_ok=True)
                path.touch()

            def page(content):
                return types.SimpleNamespace(page_content=content, metadata={})

            loader = DocumentLoader(paths)
            with patch.object(loader, "_load_document", side_effect=[
                [page("first"), page("second")], [page("archived")],
            ]):
                docs = await loader.load(source_root=root)
            self.assertEqual([doc["url"] for doc in docs], ["report.pdf", "report.pdf", "archive/report.pdf"])

    async def test_load_rejects_blob_names_that_escape_temp_dir(self):
        loader = AzureDocumentLoader.__new__(AzureDocumentLoader)
        loader.container = _Container({"../escape.txt": b"nope"})

        with self.assertRaises(ValueError):
            await loader.load()


if __name__ == "__main__":
    unittest.main()
