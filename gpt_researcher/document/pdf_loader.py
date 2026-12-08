"""PDFLoader: the LangChain loader every PDF route in the codebase uses.

It reads the file and hands the bytes to PDFEngine (gpt_researcher.document.pdf),
which parses each page with a suitable backend. Callers see the same interface
as before: one Document per page, with the same metadata.
"""

from pathlib import Path
from typing import Any, Iterator

from langchain_core.document_loaders import BaseLoader
from langchain_core.documents import Document

from .pdf import get_engine


class PDFLoader(BaseLoader):
    """Load a PDF file as one Document per page.

    Args:
        file_path: the PDF on disk (for downloaded PDFs, the temporary file).
        metadata: optional extra metadata copied into every Document, e.g.
            {"origin": "online", "link": "https://..."}. The loader's own keys
            (source, file_path, page, total_pages, title, author, parser) take
            precedence over keys with the same name in metadata.
    """

    def __init__(self, file_path: str | Path, metadata: dict[str, Any] | None = None):
        self.file_path = str(file_path)
        self.metadata = dict[str, Any](metadata or {})

    def lazy_load(self) -> Iterator[Document]:
        pdf = Path(self.file_path).read_bytes()
        pdf_engine = get_engine()
        parsed = pdf_engine.parse(pdf, source=self.metadata.get("link", self.file_path))

        shared = {
            **self.metadata,
            "source": self.file_path,
            "file_path": self.file_path,
            "total_pages": parsed.info.page_count,
            "title": parsed.info.title,
            "author": parsed.info.author,
        }
        for page in parsed.pages:
            yield Document(page_content=page.content, metadata={**shared, "page": page.index, "parser": page.backend})
