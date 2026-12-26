"""NoDriverScraper failures must not be handed back as page content.

The error text can be longer than Scraper's 100-character minimum, so it used
to be kept as the content of every page and reached the research context.
"""

import sys
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from gpt_researcher.scraper.browser.nodriver_scraper import NoDriverScraper
from gpt_researcher.scraper.scraper import Scraper
from gpt_researcher.utils.workers import WorkerPool

URL = "https://example.com/article"

# What zendriver raises when Chrome is not installed.
NO_CHROME = FileNotFoundError(
    "could not find a valid browser binary. please make sure it is installed "
    "or use the keyword argument 'browser_executable_path=/path/to/your/browser' "
)


def fake_zendriver(**start):
    return SimpleNamespace(Config=MagicMock(), start=AsyncMock(**start))


@pytest.fixture(autouse=True)
def no_shared_browsers():
    with patch.object(NoDriverScraper, "browsers", set()):
        yield


# None makes "import zendriver" raise ImportError, as when it is not installed.
@pytest.mark.parametrize("zendriver", [None, fake_zendriver(side_effect=NO_CHROME)])
async def test_browser_start_failure_is_a_failed_fetch(zendriver):
    with (
        patch.dict(sys.modules, {"zendriver": zendriver}),
        patch("gpt_researcher.scraper.scraper.validate_url"),
    ):
        scraper = Scraper([URL], "test-agent", "nodriver", WorkerPool(max_workers=1))
        assert await scraper.run() == []


async def test_page_that_does_not_open_returns_no_content():
    driver = SimpleNamespace(get=AsyncMock(return_value=None), stop=AsyncMock())
    with patch.dict(sys.modules, {"zendriver": fake_zendriver(return_value=driver)}):
        assert await NoDriverScraper(URL).scrape_async() == ("", [], "")
    driver.stop.assert_awaited_once()
