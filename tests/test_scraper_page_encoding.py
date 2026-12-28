"""TavilyExtract and FireCrawl must read the page they fetch in its own encoding.

They request the page for its title and images. requests assumes ISO-8859-1 for
a text/html response without a charset, so a UTF-8 title came back garbled and
the image URLs did not match the page.
"""
import sys
from types import SimpleNamespace

import pytest
import requests

from gpt_researcher.scraper.firecrawl.firecrawl import FireCrawl
from gpt_researcher.scraper.tavily_extract.tavily_extract import TavilyExtract

URL = "https://example.com/"

# Content-Type header, page encoding, <head> markup, title, image file name
PAGES = {
    "utf-8, not declared": ("text/html", "utf-8", "", "Цены на батареи", "фото.jpg"),
    "utf-8 in meta": ("text/html", "utf-8", '<meta charset="utf-8">', "电池价格", "图片.jpg"),
    "windows-1251 in meta": (
        "text/html", "windows-1251", '<meta charset="windows-1251">', "Цены на батареи", "фото.jpg",
    ),
    "iso-8859-1 in header": (
        "text/html; charset=ISO-8859-1", "iso-8859-1", "", "Été à Paris", "été.jpg",
    ),
}


@pytest.fixture(params=PAGES.values(), ids=PAGES)
def page(request):
    """Return a session that serves the page, its title and its image URL."""
    content_type, encoding, head, title, image = request.param
    response = requests.Response()
    response.headers["Content-Type"] = content_type
    response.encoding = requests.utils.get_encoding_from_headers(response.headers)
    response._content = (
        f'<html><head>{head}<title>{title}</title></head>'
        f'<body><img src="/{image}"></body></html>'
    ).encode(encoding)
    return SimpleNamespace(get=lambda url, timeout: response), title, URL + image


def test_tavily_title_and_images(monkeypatch, page):
    session, title, image_url = page
    client = SimpleNamespace(extract=lambda urls: {"results": [{"raw_content": "text"}]})
    monkeypatch.setenv("TAVILY_API_KEY", "test-key")
    monkeypatch.setitem(
        sys.modules, "tavily", SimpleNamespace(TavilyClient=lambda api_key: client)
    )

    _, images, scraped_title = TavilyExtract(URL, session).scrape()

    assert scraped_title == title
    assert [image["url"] for image in images] == [image_url]


def test_firecrawl_images(monkeypatch, page):
    session, title, image_url = page
    metadata = SimpleNamespace(error=None, status_code=200, title=title)
    result = SimpleNamespace(markdown="text", metadata=metadata)
    client = SimpleNamespace(scrape=lambda url, formats: result)
    monkeypatch.setenv("FIRECRAWL_API_KEY", "test-key")
    monkeypatch.setitem(
        sys.modules, "firecrawl", SimpleNamespace(FirecrawlApp=lambda api_key, api_url: client)
    )

    _, images, _ = FireCrawl(URL, session).scrape()

    assert [image["url"] for image in images] == [image_url]
