import os
import aiohttp
import tempfile
from urllib.parse import urljoin, urlsplit

from gpt_researcher.document.document import detect_utf8
from gpt_researcher.document.pdf_loader import PDFLoader
from gpt_researcher.utils.url_security import UnsafeURLError, validate_url
from langchain_community.document_loaders import (
    TextLoader,
    UnstructuredCSVLoader,
    UnstructuredExcelLoader,
    UnstructuredMarkdownLoader,
    UnstructuredPowerPointLoader,
    UnstructuredWordDocumentLoader
)

MAX_CONTENT_BYTES = 50 * 1024 * 1024  # Same cap as the PDF scraper. :-)
_SUPPORTED_EXTENSIONS = {".pdf", ".txt", ".doc", ".docx", ".pptx", ".csv", ".xls", ".xlsx", ".md"}


class OnlineDocumentLoader:

    def __init__(self, urls):
        self.urls = urls

    async def load(self) -> list:
        docs = []
        for url in self.urls:
            pages = await self._download_and_process(url)
            for page in pages:
                if page.page_content:
                    # Loaders occasionally omit metadata["source"] (custom loaders,
                    # some HTML partitions). Prefer source, then fall back to path,
                    # so the url stays a string the way DocumentLoader keeps it.
                    meta = getattr(page, "metadata", None) or {}
                    source = meta.get("source") or meta.get("file_path") or ""
                    docs.append({
                        "raw_content": page.page_content,
                        "url": source
                    })

        if not docs:
            raise ValueError("🤷 Failed to load any documents!")

        return docs

    async def _download_and_process(self, url: str) -> list:
        try:
            # Reject SSRF / local-file targets before issuing the request.
            try:
                validate_url(url)
            except UnsafeURLError as e:
                print(f"Skipping unsafe document URL {url}: {e}")
                return []

            headers = {
                "User-Agent": "Mozilla/5.0"
            }
            async with aiohttp.ClientSession() as session:
                current_url = url
                for redirects in range(6):
                    async with session.get(current_url, headers=headers, timeout=6, allow_redirects=False) as response:
                        if response.status in (301, 302, 303, 307, 308) and "Location" in response.headers:
                            if redirects == 5:
                                print(f"Too many redirects downloading {url}")
                                return []
                            current_url = urljoin(current_url, response.headers["Location"])
                            validate_url(current_url)
                            continue
                        if response.status != 200:
                            print(f"Failed to download {url}: HTTP {response.status}")
                            return []

                        chunks = bytearray()
                        async for chunk in response.content.iter_chunked(64 * 1024):
                            chunks.extend(chunk)
                            if len(chunks) > MAX_CONTENT_BYTES:
                                print(f"Skipping document larger than {MAX_CONTENT_BYTES} bytes: {url}")
                                return []
                        content = bytes(chunks)
                        extension = self._get_extension(current_url)
                        # A redirect to a download handler (e.g. download.php)
                        # can still serve the original document type.
                        if extension not in _SUPPORTED_EXTENSIONS:
                            extension = self._get_extension(url)
                        # Download endpoints may advertise the filename only in
                        # Content-Disposition, including RFC 5987 filename*.
                        # Use only a known suffix, never the remote filename
                        # itself as a local path.
                        if extension not in _SUPPORTED_EXTENSIONS:
                            disposition = getattr(response, "content_disposition", None)
                            filename = disposition.filename if disposition else None
                            if filename:
                                advertised_extension = os.path.splitext(filename)[1].lower()
                                if advertised_extension in _SUPPORTED_EXTENSIONS:
                                    extension = advertised_extension
                        # Some PDF links have no suffix (arxiv.org/pdf/<id>,
                        # ".../download"), so go by the file signature.
                        if content.startswith(b"%PDF-"):
                            extension = ".pdf"
                        with tempfile.NamedTemporaryFile(delete=False, suffix=extension) as tmp_file:
                            tmp_file.write(content)
                            tmp_file_path = tmp_file.name

                        pages = await self._load_document(tmp_file_path, extension.strip('.'))
                        for page in pages:
                            meta = getattr(page, "metadata", None)
                            if isinstance(meta, dict):
                                meta["source"] = url
                        return pages
        except UnsafeURLError as e:
            print(f"Skipping document {url}: unsafe redirect: {e}")
            return []
        except aiohttp.ClientError as e:
            print(f"Failed to process {url}")
            print(e)
            return []
        except Exception as e:
            print(f"Unexpected error processing {url}")
            print(e)
            return []

    async def _load_document(self, file_path: str, file_extension: str) -> list:
        ret_data = []
        try:
            encoding = detect_utf8(file_path) if file_extension == "txt" else None
            loader_dict = {
                "pdf": PDFLoader(file_path),
                "txt": TextLoader(file_path, encoding=encoding),
                "doc": UnstructuredWordDocumentLoader(file_path),
                "docx": UnstructuredWordDocumentLoader(file_path),
                "pptx": UnstructuredPowerPointLoader(file_path),
                "csv": UnstructuredCSVLoader(file_path, mode="elements"),
                "xls": UnstructuredExcelLoader(file_path, mode="elements"),
                "xlsx": UnstructuredExcelLoader(file_path, mode="elements"),
                "md": UnstructuredMarkdownLoader(file_path)
            }

            loader = loader_dict.get(file_extension, None)
            if loader:
                ret_data = loader.load()

        except Exception as e:
            print(f"Failed to load document : {file_path}")
            print(e)
        finally:
            os.remove(file_path)  # 删除临时文件

        return ret_data

    @staticmethod
    def _get_extension(url: str) -> str:
        # Only the URL path identifies the document type. Query strings and
        # fragments (e.g. PDF page anchors) must not become part of the suffix.
        return os.path.splitext(urlsplit(url).path)[1].lower()
