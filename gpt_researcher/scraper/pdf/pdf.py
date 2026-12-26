import os
import tempfile
from urllib.parse import unquote, urlparse

import requests

from gpt_researcher.document.pdf_loader import PDFLoader

# Higher than the 10MB HTML cap: reports and papers with figures often exceed that. :-)
MAX_CONTENT_BYTES = 50 * 1024 * 1024


def _fallback_title(link: str) -> str:
    """Derive a readable title fallback from a URL or file path when PDF metadata lacks a title."""
    try:
        parsed = urlparse(link)
        raw_name = os.path.basename(parsed.path or link)
        name = unquote(raw_name)
        stem = os.path.splitext(name)[0].replace("_", " ").replace("-", " ")
        cleaned = " ".join(stem.split())
        return cleaned or parsed.netloc or link
    except (ValueError, TypeError, AttributeError):
        return link


class PDFScraper:

    def __init__(self, link, session=None):
        """
        Initialize the scraper with a link and an optional session.

        Args:
          link (str): The URL or local file path of the PDF document.
          session (requests.Session, optional): An optional session for making HTTP requests.
        """
        self.link = link
        self.session = session

    def is_url(self) -> bool:
        """
        Check if the provided `link` is a valid URL.

        Returns:
          bool: True if the link is a valid URL, False otherwise.
        """
        try:
            result = urlparse(self.link)
            return all([result.scheme, result.netloc])  # Check for valid scheme and network location
        except Exception:
            return False

    def scrape(self) -> tuple[str, list[str], str]:
        """
        The `scrape` function uses PDFLoader to load a document from the provided link (either URL or local file)
        and returns the document as a string.

        Returns:
          str: A string representation of the loaded document.
        """
        try:
            if self.is_url():
                http = self.session or requests
                try:
                    response = http.get(self.link, timeout=(5, 30), stream=True)
                    response.raise_for_status()
                except requests.exceptions.SSLError:
                    import logging
                    logging.getLogger(__name__).warning(
                        f"SSL verification failed for {self.link}, retrying without verification"
                    )
                    response = http.get(self.link, timeout=(5, 30), stream=True, verify=False)
                    response.raise_for_status()

                downloaded = 0
                with tempfile.NamedTemporaryFile(delete=False, suffix=".pdf") as temp_file:
                    temp_filename = temp_file.name  # Get the temporary file name
                    for chunk in response.iter_content(chunk_size=8192):
                        downloaded += len(chunk)
                        if downloaded > MAX_CONTENT_BYTES:
                            break
                        temp_file.write(chunk)  # Write the downloaded content to the temporary file

                if downloaded > MAX_CONTENT_BYTES:
                    # The body was not fully read, so free the connection explicitly. :-)
                    response.close()
                    print(f"Skipping PDF larger than {MAX_CONTENT_BYTES} bytes: {self.link}")
                    try:
                        os.remove(temp_filename)
                    except OSError:
                        pass
                    return "", [], ""

                # Always clean up the downloaded temp file, even if loading fails
                # (PDFLoader.load() can raise on a malformed/partial PDF).
                try:
                    loader = PDFLoader(temp_filename)
                    doc = loader.load()
                finally:
                    try:
                        os.remove(temp_filename)
                    except OSError:
                        pass
            else:
                loader = PDFLoader(self.link)
                doc = loader.load()

            # Extract the content, image (if any), and title from the document.
            image = []
            # Retrieve content from ALL pages to ensure PDFs with cover pages pass validation.
            content = "\n".join(page.page_content for page in doc)
            title = (doc[0].metadata.get("title") or "").strip() if doc else ""
            if doc and not title:
                title = _fallback_title(self.link)
            return content, image, title

        except requests.exceptions.Timeout:
            print(f"Download timed out. Please check the link : {self.link}")
            return "", [], ""
        except Exception as e:
            print(f"Error loading PDF : {self.link} {e}")
            return "", [], ""
