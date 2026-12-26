"""Distinct image resources must survive report image selection."""

from types import SimpleNamespace

import pytest
from bs4 import BeautifulSoup

from gpt_researcher.scraper.utils import get_relevant_images
from gpt_researcher.skills.browser import BrowserManager


def select(urls, k=4, existing=()):
    soup = BeautifulSoup("".join(f'<img src="{url}">' for url in urls), "html.parser")
    images = get_relevant_images(soup, "https://source.example/article")
    manager = BrowserManager.__new__(BrowserManager)
    manager.researcher = SimpleNamespace(research_images=list(existing))
    return manager.select_top_images(images, k=k)


@pytest.mark.parametrize(
    "urls",
    [
        ["https://one.example/chart.png", "https://two.example/chart.png"],
        ["https://example.com/2024/chart.png", "https://example.com/2025/chart.png"],
        ["https://example.com/image?id=1", "https://example.com/image?id=2"],
        ["https://example.com/images/?id=1", "https://example.com/images/?id=2"],
    ],
    ids=["different-hosts", "different-directories", "query-ids", "empty-filenames"],
)
def test_keep_distinct_image_urls(urls):
    assert select(urls) == urls


def test_duplicate_url_does_not_consume_an_image_slot():
    first, second = "https://example.com/a.png", "https://example.com/b.png"
    assert select([first, first, second], k=2) == [first, second]


def test_fragments_do_not_identify_different_image_resources():
    url = "https://example.com/a.png"
    assert select([url + "#first", url + "#second"]) == [url + "#first"]


def test_keep_the_limit_and_skip_existing_images():
    urls = [f"https://example.com/{i}.png" for i in range(4)]
    assert select(urls, k=2, existing=urls[:1]) == urls[1:3]
