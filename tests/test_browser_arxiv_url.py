"""The browser scraper must scrape pages that merely mention arXiv in the URL.

``Scraper.get_scraper`` already sends arxiv.org links to ``ArxivScraper``, so a
substring check here only caught unrelated pages.
"""

from unittest.mock import MagicMock

import pytest

from gpt_researcher.scraper.browser import browser


@pytest.mark.parametrize(
    "url",
    [
        "https://example.com/blog/what-is-arxiv",
        "https://example.com/post?ref=arxiv",
    ],
)
def test_url_mentioning_arxiv_is_scraped_as_a_page(monkeypatch, url):
    scraper = browser.BrowserScraper.__new__(browser.BrowserScraper)
    scraper.url = url
    scraper.driver = MagicMock()
    scraper.driver.execute_script.return_value = (
        "<html><head><title>Guide</title></head>"
        "<body><p>Text that is really on this page.</p></body></html>"
    )
    scraper._scroll_to_bottom = lambda: None
    # Selenium names are bound lazily by _import_selenium().
    for name in ("WebDriverWait", "EC", "By"):
        monkeypatch.setattr(browser, name, MagicMock(), raising=False)
    monkeypatch.setattr(browser, "TimeoutException", TimeoutError, raising=False)

    text, _, title = scraper.scrape_text_with_selenium()

    assert "Text that is really on this page." in text
    assert title == "Guide"
