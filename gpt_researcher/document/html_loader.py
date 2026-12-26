from collections.abc import Iterator

from bs4 import BeautifulSoup
from langchain_core.document_loaders import BaseLoader
from langchain_core.documents import Document


class HTMLLoader(BaseLoader):
    """Load a local HTML file as one Document, with the text extraction web pages get.

    LangChain's BSHTMLLoader joins text nodes with nothing between them, so
    neighbouring paragraphs, list items and table cells ran together.
    """

    def __init__(self, file_path: str, open_encoding: str | None = None):
        self.file_path = str(file_path)
        self.open_encoding = open_encoding

    def lazy_load(self) -> Iterator[Document]:
        # Importing any scraper module loads the whole scraper package, which
        # itself imports from gpt_researcher.document.
        from gpt_researcher.scraper.utils import extract_title, get_text_from_soup

        with open(self.file_path, "r", encoding=self.open_encoding) as f:
            soup = BeautifulSoup(f, "lxml")

        # A page with no text, such as one that only holds an image, keeps its
        # whitespace: DocumentLoader treats a fully empty document as a failure.
        yield Document(
            page_content=get_text_from_soup(soup) or soup.get_text(),
            metadata={"source": self.file_path, "title": extract_title(soup)},
        )
