import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock

from gpt_researcher.agent import GPTResearcher
from gpt_researcher.skills import browser


def test_browse_urls_skips_all_previously_collected_images(monkeypatch):
    # Exercise the real image collection without initializing model providers.
    researcher = GPTResearcher.__new__(GPTResearcher)
    researcher.research_images = []
    researcher.research_sources = []
    researcher.verbose = False
    researcher.cfg = SimpleNamespace()
    manager = browser.BrowserManager.__new__(browser.BrowserManager)
    manager.researcher = researcher
    manager.worker_pool = None

    existing = [f"https://example.test/old-{i}.png" for i in range(12)]
    fresh = [f"https://example.test/new-{i}.png" for i in range(4)]
    batches = [existing[i : i + 4] for i in range(0, 12, 4)]
    batches.append(existing[10:] + fresh)
    scrape = AsyncMock(
        side_effect=[
            ([], [{"url": url, "score": len(batch) - i} for i, url in enumerate(batch)])
            for batch in batches
        ]
    )
    monkeypatch.setattr(browser, "scrape_urls", scrape)

    async def browse():
        for i in range(len(batches)):
            await manager.browse_urls([f"https://example.test/source-{i}"])

    asyncio.run(browse())

    assert researcher.research_images == existing + fresh
    assert researcher.get_research_images() == existing[:10]
