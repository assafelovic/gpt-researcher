"""Web scraper module for GPT Researcher.

This module provides the Scraper class that extracts content from URLs
using various scraping backends (BeautifulSoup, PDF, Browser, etc.).
"""

import asyncio
import importlib
import logging
import subprocess
import sys
from importlib.metadata import entry_points
from urllib.parse import urlparse

import requests
from colorama import Fore, init

from gpt_researcher.observability import emit_research_event
from gpt_researcher.utils.workers import WorkerPool
from gpt_researcher.utils.url_security import UnsafeURLError, validate_url, validate_redirect_hook

from . import (
    ArxivScraper,
    BeautifulSoupScraper,
    BrowserScraper,
    FireCrawl,
    NoDriverScraper,
    PDFScraper,
    TavilyExtract,
    WebBaseLoaderScraper,
)

logger = logging.getLogger(__name__)

#: Entry-point group that third-party packages use to register scrapers.
SCRAPER_ENTRY_POINT_GROUP = "gpt_researcher.scrapers"

# Known anti-bot/challenge-page markers, case-insensitive substring match.
# These pages return HTTP 200 with real (often large) HTML bodies, so
# neither an exception nor the short-content check below catches them --
# without this, a block/challenge page is ingested as if it were the
# article's real content. Each marker is anchored specifically enough to
# avoid colliding with ordinary prose (e.g. "researchgate - temporarily
# unavailable", not the bare phrase "temporarily unavailable", which a
# legitimate article about an unrelated outage could plausibly contain).
# Not exhaustive; add more as new blockers are observed in practice.
_BLOCK_PAGE_MARKERS = (
    "anubis uses a proof-of-work scheme",  # HAL and other Anubis-fronted sites
    "making sure you're not a bot",
    "checking your browser before accessing",
    "enable javascript and cookies to continue",
    "researchgate - temporarily unavailable",  # ResearchGate's specific wording
    "please verify you are a human",
    "attention required! | cloudflare",
    "sorry, you have been blocked",
    # "Client Challenge" interstitial (e.g. wikiHow, Clas Ohlson): served to
    # plain HTTP clients in place of the page, ~300 chars, so it clears the
    # 100-char minimum. Its sentences sit on separate lines, so the marker is
    # one sentence, in both apostrophe styles.
    "a required part of this site couldn\u2019t load",
    "a required part of this site couldn't load",
)

# Block pages are the entire response body -- a "please wait" message, not
# a real article -- so they're always short and always appear at the very
# start of the content. Checking only a prefix avoids lower-casing and
# scanning multi-megabyte legitimate documents on every scrape.
_BLOCK_PAGE_CHECK_PREFIX_LEN = 5_000

# Word-list/vocab dumps (plain lists of unrelated words, no prose) scrape
# cleanly and can dominate a report's context, since they lexically match
# almost any query. They have essentially zero sentence-ending punctuation
# relative to their size, unlike any real prose (even dense technical
# writing has a period every ~100-200 characters). Size alone isn't used as
# a signal -- long legitimate documents exist -- only the near-total absence
# of sentence structure combined with real size is checked, to keep the
# false-positive rate on real content low. Includes CJK fullwidth sentence
# terminators (。！？) alongside the Latin ones, so long-form Chinese/
# Japanese/Korean prose -- which never uses "." "!" "?" -- isn't
# misclassified as a word list purely for lacking ASCII punctuation.
_MIN_LENGTH_FOR_WORDLIST_CHECK = 200_000
_MAX_SENTENCE_DENSITY = 1 / 5000  # at most 1 sentence-ending mark per 5000 chars
_SENTENCE_ENDING_CHARS = frozenset(".!?。！？")


def _looks_like_block_page(text: str) -> bool:
    prefix = text[:_BLOCK_PAGE_CHECK_PREFIX_LEN].lower()
    return any(marker in prefix for marker in _BLOCK_PAGE_MARKERS)


def _looks_like_word_list(text: str) -> bool:
    if len(text) < _MIN_LENGTH_FOR_WORDLIST_CHECK:
        return False
    sentence_endings = sum(1 for ch in text if ch in _SENTENCE_ENDING_CHARS)
    return (sentence_endings / len(text)) < _MAX_SENTENCE_DENSITY


# get_scraper() picks a backend from the URL's suffix, but PDFs served from
# institutional repositories (DSpace/EPrints-style download endpoints) are
# routed by content type, not a file extension -- e.g.
# "scholarspace.manoa.hawaii.edu/bitstreams/<uuid>/download" has none. Those
# fall through to a text/HTML scraper, which has no way to decode the PDF
# body and returns its raw bytes (FlateDecode streams, xref tables, /Annot
# objects) as if it were the page's real text -- silently: no exception, a
# normal-looking content_length, just unusable content.
#
# These tokens are PDF's own internal structural syntax; they essentially
# never occur, even coincidentally, in real prose. Two independent hits is
# enough to be confident this is raw PDF, not text that happens to contain
# one of these words in isolation.
_PDF_STRUCTURE_MARKERS = ("endobj", "endstream", "/FlateDecode", "xref", "trailer")
_MIN_PDF_MARKER_HITS = 2


def _looks_like_unextracted_pdf(text: str) -> bool:
    if text.startswith("%PDF-"):
        return True
    hits = sum(1 for marker in _PDF_STRUCTURE_MARKERS if marker in text)
    return hits >= _MIN_PDF_MARKER_HITS


def _load_plugin_scraper(name: str):
    """Load a scraper class that an installed package registered by name."""
    for entry_point in entry_points(group=SCRAPER_ENTRY_POINT_GROUP, name=name):
        try:
            loaded = entry_point.load()
        except Exception as exc:
            logger.warning(f"Failed to load scraper plugin '{name}' ({entry_point.value}): {exc}")
            return None
        if not isinstance(loaded, type):
            logger.warning(
                f"Scraper plugin '{name}' ({entry_point.value}) resolved to "
                f"{type(loaded).__name__}, not a scraper class; ignoring it"
            )
            return None
        return loaded
    return None


class Scraper:
    """
    Scraper class to extract the content from the links
    """

    def __init__(
        self,
        urls,
        user_agent,
        scraper,
        worker_pool: WorkerPool,
        event_handler=None,
    ):
        """
        Initialize the Scraper class.
        Args:
            urls: List of URLs to scrape (duplicates will be removed)
        """
        # Optimization: Remove duplicate URLs to avoid redundant scraping
        unique_urls = list(dict.fromkeys(urls))  # Preserves order while removing duplicates
        duplicates_removed = len(urls) - len(unique_urls)

        self.urls = unique_urls
        self.session = requests.Session()
        self.session.hooks["response"].append(validate_redirect_hook)
        self.session.headers.update({"User-Agent": user_agent})
        self.scraper = scraper
        if self.scraper == "tavily_extract":
            self._check_pkg(self.scraper)
        if self.scraper == "firecrawl":
            self._check_pkg(self.scraper)
        self.logger = logging.getLogger(__name__)
        self.worker_pool = worker_pool
        self.event_handler = event_handler

        # Log deduplication results if duplicates were found
        if duplicates_removed > 0:
            self.logger.info(
                f"Removed {duplicates_removed} duplicate URL(s). "
                f"Scraping {len(unique_urls)} unique URLs instead of {len(urls)}."
            )

    async def run(self):
        """
        Extracts the content from the links
        """
        contents = await asyncio.gather(
            *(self.extract_data_from_url(url, self.session) for url in self.urls)
        )

        for content in contents:
            if not isinstance(content, dict):
                continue
            raw_content = content.get("raw_content")
            event = "fetch_succeeded" if raw_content is not None else "fetch_failed"
            fields = {
                "url": content.get("url") or "",
                "scraper": self.scraper,
                "content_length": len(raw_content or ""),
            }
            if raw_content is None:
                fields["reason_code"] = (
                    content.get("failure_reason") or "CONTENT_UNAVAILABLE"
                )
            await emit_research_event(
                self.event_handler,
                event,
                **fields,
            )

        # extract_data_from_url is expected to return a dict, but a buggy backend
        # or cancelled worker can still yield None / non-dict. Indexing those with
        # content["raw_content"] crashes the whole gather result and drops good rows.
        res = [
            content
            for content in contents
            if isinstance(content, dict) and content.get("raw_content") is not None
        ]
        return res

    def _check_pkg(self, scrapper_name: str) -> None:
        """
        Checks and ensures required Python packages are available for scrapers that need
        dependencies beyond requirements.txt. When adding a new scraper to the repo, update `pkg_map`
        with its required information and call check_pkg() during initialization.
        """
        pkg_map = {
            "tavily_extract": {
                "package_installation_name": "tavily-python",
                "import_name": "tavily",
            },
            "firecrawl": {
                "package_installation_name": "firecrawl-py",
                "import_name": "firecrawl",
            },
        }
        pkg = pkg_map[scrapper_name]
        if not importlib.util.find_spec(pkg["import_name"]):
            pkg_inst_name = pkg["package_installation_name"]
            init(autoreset=True)
            print(Fore.YELLOW + f"{pkg_inst_name} not found. Attempting to install...")
            try:
                subprocess.check_call(
                    [sys.executable, "-m", "pip", "install", pkg_inst_name]
                )
                importlib.invalidate_caches()
                print(Fore.GREEN + f"{pkg_inst_name} installed successfully.")
            except subprocess.CalledProcessError:
                raise ImportError(
                    Fore.RED
                    + f"Unable to install {pkg_inst_name}. Please install manually with "
                    f"`pip install -U {pkg_inst_name}`"
                )

    async def extract_data_from_url(self, link, session):
        """
        Extracts the data from the link with logging
        """
        async with self.worker_pool.throttle():
            try:
                # Reject SSRF / local-file targets (internal hosts, cloud metadata
                # endpoints, file:// paths, etc.) before any request is made.
                try:
                    validate_url(link)
                except UnsafeURLError as e:
                    self.logger.warning(f"Skipping unsafe URL {link}: {e}")
                    return {
                        "url": link,
                        "raw_content": None,
                        "image_urls": [],
                        "title": "",
                    }

                Scraper = self.get_scraper(link)
                scraper = Scraper(link, session)

                # Get scraper name
                scraper_name = scraper.__class__.__name__
                self.logger.info(f"\n=== Using {scraper_name} ===")

                # Get content
                if hasattr(scraper, "scrape_async"):
                    content, image_urls, title = await scraper.scrape_async()
                else:
                    (
                        content,
                        image_urls,
                        title,
                    ) = await asyncio.get_running_loop().run_in_executor(
                        self.worker_pool.executor, scraper.scrape
                    )

                if not content or len(content) < 100:
                    reason = getattr(scraper, "failure_reason", None)
                    return self._reject(
                        link, title, reason or "Content too short or empty"
                    )

                # Log results
                self.logger.info(f"\nTitle: {title}")
                self.logger.info(f"Content length: {len(content)} characters")
                self.logger.info(f"Number of images: {len(image_urls)}")
                self.logger.info(f"URL: {link}")
                self.logger.info("=" * 50)

                if _looks_like_block_page(content):
                    return self._reject(link, title, "Anti-bot/challenge page detected")

                if _looks_like_word_list(content):
                    return self._reject(link, title, "Word-list-like content detected")

                if _looks_like_unextracted_pdf(content) and Scraper is not PDFScraper:
                    self.logger.warning(
                        f"{link} looks like unextracted PDF binary via {scraper_name} "
                        f"(no .pdf suffix, so get_scraper() didn't route it to "
                        f"PDFScraper) -- retrying with PDFScraper"
                    )
                    retried = await self._retry_as_pdf(link, session)
                    if retried is not None:
                        return retried
                    self.logger.warning(f"PDFScraper retry also failed for {link}")
                    return {
                        "url": link,
                        "raw_content": None,
                        "image_urls": [],
                        "title": title,
                    }

                return {
                    "url": link,
                    "raw_content": content,
                    "image_urls": image_urls,
                    "title": title,
                }

            except Exception as e:
                self.logger.error(f"Error processing {link}: {str(e)}")
                return {"url": link, "raw_content": None, "image_urls": [], "title": ""}

    def _reject(self, link, title, reason):
        """Treat a fetched-but-unusable page as a scrape failure, in the same
        shape a raised exception or too-short content already returns --
        downstream code (Scraper.run) drops any raw_content: None entry.

        ``failure_reason`` is additive metadata for callers that inspect a
        failed row before that filtering step.
        """
        self.logger.warning(f"{reason} for {link}, treating as fetch failure")
        return {
            "url": link,
            "raw_content": None,
            "image_urls": [],
            "title": title,
            "failure_reason": reason,
        }


    async def _retry_as_pdf(self, link, session):
        """Re-fetch link with PDFScraper after the scraper get_scraper()
        originally picked returned unextracted PDF binary.

        Returns the normal extract_data_from_url result dict on success, or
        None if the retry also failed to produce usable content (so the
        caller falls back to treating this as an ordinary fetch failure
        instead of passing binary through).
        """
        scraper = PDFScraper(link, session)
        content, image_urls, title = await asyncio.get_running_loop().run_in_executor(
            self.worker_pool.executor, scraper.scrape
        )
        if not content or len(content) < 100:
            return None
        if (
            _looks_like_unextracted_pdf(content)
            or _looks_like_block_page(content)
            or _looks_like_word_list(content)
        ):
            self.logger.warning(
                f"PDFScraper retry for {link} recovered content that still "
                f"fails quality checks -- treating as failed recovery"
            )
            return None
        self.logger.info(f"PDFScraper retry recovered {len(content)} characters for {link}")
        return {
            "url": link,
            "raw_content": content,
            "image_urls": image_urls,
            "title": title,
        }

    def get_scraper(self, link):
        """
        The function `get_scraper` determines the appropriate scraper class based on the provided link
        or a default scraper if none matches.

        Args:
          link: The `get_scraper` method takes a `link` parameter which is a URL link to a webpage or a
        PDF file. Based on the type of content the link points to, the method determines the appropriate
        scraper class to use for extracting data from that content.

        Returns:
          The `get_scraper` method returns the scraper class based on the provided link. The method
        checks the link to determine the appropriate scraper class to use based on predefined mappings
        in the `SCRAPER_CLASSES` dictionary. If the link ends with ".pdf", it selects the
        `PDFScraper` class. URLs hosted by arxiv.org or its subdomains
        select `ArxivScraper`. Any other name is looked up among installed
        plugins registered under the `gpt_researcher.scrapers` entry-point
        group. Built-in names always win.
        """

        SCRAPER_CLASSES = {
            "pdf": PDFScraper,
            "arxiv": ArxivScraper,
            "bs": BeautifulSoupScraper,
            "web_base_loader": WebBaseLoaderScraper,
            "browser": BrowserScraper,
            "nodriver": NoDriverScraper,
            "tavily_extract": TavilyExtract,
            "firecrawl": FireCrawl,
        }

        scraper_key = None

        # Inspect only the path component so query strings / fragments don't
        # hide the extension (e.g. signed CDN/S3 links like "…/doc.pdf?sig=…").
        # Match case-insensitively because ".PDF" is a perfectly valid suffix.
        parsed_url = urlparse(link)
        path = parsed_url.path
        # A trailing DNS root dot still identifies the same host.
        hostname = (parsed_url.hostname or "").removesuffix(".")
        if path.lower().endswith(".pdf"):
            scraper_key = "pdf"
        elif hostname == "arxiv.org" or hostname.endswith(".arxiv.org"):
            scraper_key = "arxiv"
        else:
            scraper_key = self.scraper

        scraper_class = SCRAPER_CLASSES.get(scraper_key)
        if scraper_class is None:
            scraper_class = _load_plugin_scraper(scraper_key)
        if scraper_class is None:
            raise Exception("Scraper not found.")

        return scraper_class
