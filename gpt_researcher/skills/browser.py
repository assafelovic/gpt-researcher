"""Browser manager skill for GPT Researcher.

This module provides the BrowserManager class that handles web scraping
and content extraction from URLs.
"""

import asyncio

from gpt_researcher.utils.workers import WorkerPool

from ..actions.utils import stream_output
from ..actions.web_scraping import scrape_urls
from ..observability import emit_research_event
from ..scraper.utils import get_image_hash


class BrowserManager:
    """Manages web browsing and content scraping for research.

    This class handles URL scraping, content extraction, and image
    selection during the research process.

    Attributes:
        researcher: The parent GPTResearcher instance.
        worker_pool: Pool of workers for parallel scraping.
    """

    def __init__(self, researcher):
        """Initialize the BrowserManager.

        Args:
            researcher: The GPTResearcher instance that owns this manager.
        """
        self.researcher = researcher
        self.worker_pool = WorkerPool(
            researcher.cfg.max_scraper_workers,
            researcher.cfg.scraper_rate_limit_delay
        )

    async def browse_urls(self, urls: list[str]) -> list[dict]:
        """
        Scrape content from a list of URLs.

        Args:
            urls (list[str]): list of URLs to scrape.

        Returns:
            list[dict]: list of scraped content results.
        """
        if self.researcher.verbose:
            await stream_output(
                "logs",
                "scraping_urls",
                f"🌐 Scraping content from {len(urls)} URLs...",
                self.researcher.websocket,
            )

        event_handler = getattr(self.researcher, "research_observer", None)
        cache = getattr(self.researcher, "research_cache", None)
        if cache is None:
            scraped_content, images = await scrape_urls(
                urls,
                self.researcher.cfg,
                self.worker_pool,
                event_handler=event_handler,
            )
        else:
            scraped_content, images = await self._browse_urls_with_cache(
                urls, cache, event_handler
            )
        self.researcher.add_research_sources(scraped_content)
        new_images = self.select_top_images(images, k=4)  # Select top 4 images
        self.researcher.add_research_images(new_images)

        if self.researcher.verbose:
            await stream_output(
                "logs",
                "scraping_content",
                f"📄 Scraped {len(scraped_content)} pages of content",
                self.researcher.websocket,
            )
            await stream_output(
                "logs",
                "scraping_images",
                f"🖼️ Selected {len(new_images)} new images from {len(images)} total images",
                self.researcher.websocket,
                True,
                new_images,
            )
            await stream_output(
                "logs",
                "scraping_complete",
                f"🌐 Scraping complete",
                self.researcher.websocket,
            )

        return scraped_content

    async def _browse_urls_with_cache(
        self, urls: list[str], cache, event_handler
    ) -> tuple[list[dict], list[dict]]:
        """Serve cached pages from ``cache`` and scrape only the rest.

        Rows keep the order of ``urls`` so downstream ranking sees the same
        sequence it would without the cache. Freshly scraped rows are stored
        for later runs; failed scrapes never reach the cache because
        ``scrape_urls`` has already dropped them.
        """
        scraper_name = str(getattr(self.researcher.cfg, "scraper", "") or "")
        cached_rows: dict[str, dict] = {}
        to_fetch: list[str] = []
        for url in dict.fromkeys(urls):
            row = None
            if isinstance(url, str):
                row = await asyncio.to_thread(cache.get_scraped_page, scraper_name, url)
            if row is None:
                to_fetch.append(url)
                continue
            cached_rows[url] = row
            await emit_research_event(
                event_handler,
                "fetch_cached",
                url=url,
                scraper=scraper_name,
                content_length=len(row.get("raw_content") or ""),
            )

        fetched: list[dict] = []
        images: list[dict] = []
        if to_fetch:
            fetched, images = await scrape_urls(
                to_fetch,
                self.researcher.cfg,
                self.worker_pool,
                event_handler=event_handler,
            )
            for row in fetched:
                await asyncio.to_thread(cache.set_scraped_page, scraper_name, row)

        for row in cached_rows.values():
            images.extend(row.get("image_urls") or [])

        if self.researcher.verbose and cached_rows:
            await stream_output(
                "logs",
                "scraping_cache",
                f"Reused {len(cached_rows)} cached pages, scraping {len(to_fetch)}",
                self.researcher.websocket,
            )

        # Scraped rows carry the URL they were requested with; anything that
        # doesn't match one is kept, after the ordered rows.
        requested = set(to_fetch)
        fetched_by_url: dict[str, dict] = {}
        extra: list[dict] = []
        for row in fetched:
            url = row.get("url")
            if url not in requested or url in fetched_by_url:
                extra.append(row)
            else:
                fetched_by_url[url] = row

        ordered = [
            cached_rows.get(url) or fetched_by_url.get(url)
            for url in dict.fromkeys(urls)
            if url in cached_rows or url in fetched_by_url
        ]
        ordered.extend(extra)
        return ordered, images

    def select_top_images(self, images: list[dict], k: int = 2) -> list[str]:
        """
        Select most relevant images and remove duplicates based on image content.

        Args:
            images (list[dict]): list of image dictionaries with 'url' and 'score' keys.
            k (int): Number of top images to select if no high-score images are found.

        Returns:
            list[str]: list of selected image URLs.
        """
        unique_images = []
        seen_hashes = set()
        # The getter returns a limited list for reports. Check the full history here.
        current_research_images = set(self.researcher.research_images)

        # Process images in descending order of their scores
        for img in sorted(images, key=lambda im: im["score"], reverse=True):
            img_hash = get_image_hash(img['url'])
            if (
                img_hash
                and img_hash not in seen_hashes
                and img['url'] not in current_research_images
            ):
                seen_hashes.add(img_hash)
                unique_images.append(img["url"])

                if len(unique_images) == k:
                    break

        return unique_images
