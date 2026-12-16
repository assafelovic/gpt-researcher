import asyncio
import codecs
import os
from collections import defaultdict
from pathlib import Path
from typing import List, Union
from langchain_community.document_loaders import (
    TextLoader,
    UnstructuredCSVLoader,
UnstructuredEPubLoader,
    UnstructuredExcelLoader,
    UnstructuredMarkdownLoader,
    UnstructuredPowerPointLoader,
    UnstructuredWordDocumentLoader
)
from langchain_community.document_loaders import BSHTMLLoader

from gpt_researcher.document.pdf_loader import PDFLoader


def detect_utf8(file_path: str) -> str | None:
    """Return "utf-8-sig" if the file decodes as UTF-8, else None.

    TextLoader and BSHTMLLoader otherwise open files with the locale encoding,
    which on Windows is a code page such as cp1252 that rejects or garbles
    UTF-8. Non-UTF-8 files keep that default; "utf-8-sig" also drops a BOM.
    """
    decoder = codecs.getincrementaldecoder("utf-8")()
    with open(file_path, "rb") as f:
        try:
            # Discard decoded chunks so the encoding probe uses bounded memory.
            while chunk := f.read(64 * 1024):
                decoder.decode(chunk)
            decoder.decode(b"", final=True)
        except UnicodeDecodeError:
            return None
    return "utf-8-sig"


def _disambiguate_sources(files: list[tuple[str, str, list[dict]]]) -> None:
    """Expand ambiguous labels only, counting distinct nonempty files, not pages."""
    groups = defaultdict(dict)
    for path, label, docs in files:
        if docs:
            groups[label].setdefault(Path(os.path.abspath(path)), []).extend(docs)

    # A new label for an explicit file may already belong to a directory walk.
    used = {label for label, paths in groups.items() if len(paths) == 1}
    for label, paths in groups.items():
        if len(paths) == 1:
            continue
        try:
            root = Path(os.path.commonpath(paths))
        except ValueError:  # Different Windows drives.
            root = None

        for index, (path, docs) in enumerate(paths.items(), 1):
            # Never expose a full path just because only the filesystem root is shared.
            if root is not None and root.name:
                source = path.relative_to(root).as_posix()
            else:
                source = f"source-{index}/{label}"
            while source in used:
                source = f"source-{index}/{source}"
            used.add(source)
            for doc in docs:
                doc["url"] = source


class DocumentLoader:

    def __init__(self, path: Union[str, List[str]]):
        self.path = path

    async def load(self) -> list:
        tasks = []

        async def load_file(file_path_str: str, directory: str | None = None):
            filename = os.path.basename(file_path_str)
            _, ext_with_dot = os.path.splitext(filename)
            file_extension = ext_with_dot.strip(".").lower()
            relative_source = (
                Path(file_path_str).relative_to(directory).as_posix()
                if directory is not None
                else None
            )
            docs = []
            for page in await self._load_document(file_path_str, file_extension):
                if page.page_content:
                    meta = getattr(page, "metadata", None) or {}
                    source = meta.get("source") or meta.get("file_path")
                    docs.append({
                        "raw_content": page.page_content,
                        "url": (relative_source or os.path.basename(source)) if source else "",
                    })
            return file_path_str, relative_source or filename, docs

        def add_path(p: Union[str, bytes, os.PathLike]):
            p_str = os.fspath(p) if not isinstance(p, bytes) else os.fsdecode(p)
            if os.path.isfile(p_str):
                tasks.append(load_file(p_str))
            elif os.path.isdir(p_str):
                for root, _, files in os.walk(p_str):
                    for file in files:
                        tasks.append(load_file(os.path.join(root, file), directory=p_str))

        if isinstance(self.path, list):
            for item in self.path:
                add_path(item)
        elif isinstance(self.path, (str, bytes, os.PathLike)):
            add_path(self.path)
        else:
            raise ValueError("Invalid type for path. Expected str, bytes, os.PathLike, or list thereof.")

        files = await asyncio.gather(*tasks)
        _disambiguate_sources(files)
        docs = [doc for _, _, file_docs in files for doc in file_docs]

        if not docs:
            raise ValueError("🤷 Failed to load any documents!")

        return docs

    async def _load_document(self, file_path: str, file_extension: str) -> list:
        ret_data = []
        try:
            encoding = detect_utf8(file_path) if file_extension in ("txt", "html", "htm") else None
            loader_factories = {
                "pdf": lambda: PDFLoader(file_path),
                "epub": lambda: UnstructuredEPubLoader(file_path),
                "txt": lambda: TextLoader(file_path, encoding=encoding),
                "doc": lambda: UnstructuredWordDocumentLoader(file_path),
                "docx": lambda: UnstructuredWordDocumentLoader(file_path),
                "pptx": lambda: UnstructuredPowerPointLoader(file_path),
                "csv": lambda: UnstructuredCSVLoader(file_path, mode="elements"),
                "xls": lambda: UnstructuredExcelLoader(file_path, mode="elements"),
                "xlsx": lambda: UnstructuredExcelLoader(file_path, mode="elements"),
                "md": lambda: UnstructuredMarkdownLoader(file_path),
                "html": lambda: BSHTMLLoader(file_path, open_encoding=encoding),
                "htm": lambda: BSHTMLLoader(file_path, open_encoding=encoding)
            }

            loader_factory = loader_factories.get(file_extension)
            if loader_factory:
                loader = loader_factory()
                try:
                    ret_data = loader.load()
                except Exception as e:
                    print(
                        f"Failed to load {file_extension or 'unknown'} document: {file_path}"
                    )
                    print(e)

        except Exception as e:
            print(f"Failed to load document : {file_path}")
            print(e)

        return ret_data
