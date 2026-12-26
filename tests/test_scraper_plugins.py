"""Third-party scrapers registered through the entry-point group."""

import asyncio

import pytest

from gpt_researcher.scraper import scraper as scraper_module
from gpt_researcher.scraper import ArxivScraper, BeautifulSoupScraper, PDFScraper
from gpt_researcher.scraper.scraper import SCRAPER_ENTRY_POINT_GROUP, Scraper
from gpt_researcher.utils.workers import WorkerPool

LINK = "https://docs.python.org/3/howto/asyncio.html"


class AcmeScraper:
    def __init__(self, link, session=None):
        self.link = link

    def scrape(self):
        return "# Acme\n" + "Page text. " * 40, [], "Acme title"


class FakeEntryPoint:
    def __init__(self, name, target=None, error=None):
        self.name = name
        self.value = f"acme_plugin:{name}"
        self.group = SCRAPER_ENTRY_POINT_GROUP
        self._target = target
        self._error = error

    def load(self):
        if self._error:
            raise self._error
        return self._target


@pytest.fixture
def installed(monkeypatch):
    """Pretend the given entry points are installed; record each lookup."""
    lookups = []

    def install(*eps):
        def fake_entry_points(*, group, name):
            lookups.append((group, name))
            return [ep for ep in eps if ep.group == group and ep.name == name]

        monkeypatch.setattr(scraper_module, "entry_points", fake_entry_points)

    install.lookups = lookups
    return install


def _scraper(name):
    return Scraper(urls=[LINK], user_agent="ua", scraper=name, worker_pool=None)


def test_plugin_scraper_resolves_by_name(installed):
    installed(FakeEntryPoint("acme", AcmeScraper))
    assert _scraper("acme").get_scraper(LINK) is AcmeScraper
    assert installed.lookups == [(SCRAPER_ENTRY_POINT_GROUP, "acme")]


def test_unknown_name_without_plugin_raises_scraper_not_found(installed):
    installed()
    with pytest.raises(Exception, match="Scraper not found"):
        _scraper("does-not-exist").get_scraper(LINK)


def test_builtin_name_cannot_be_shadowed(installed):
    installed(FakeEntryPoint("bs", AcmeScraper))
    assert _scraper("bs").get_scraper(LINK) is BeautifulSoupScraper


def test_builtin_names_never_load_plugins(installed):
    installed(FakeEntryPoint("acme", AcmeScraper))
    _scraper("bs").get_scraper(LINK)
    assert installed.lookups == []


def test_pdf_and_arxiv_routing_wins_over_a_plugin(installed):
    installed(FakeEntryPoint("acme", AcmeScraper))
    scraper = _scraper("acme")
    assert scraper.get_scraper("https://docs.python.org/paper.pdf") is PDFScraper
    assert scraper.get_scraper("https://arxiv.org/abs/1706.03762") is ArxivScraper
    assert installed.lookups == []


def test_broken_plugin_is_skipped_with_a_warning(installed, caplog):
    installed(FakeEntryPoint("acme", error=ImportError("missing dependency")))
    with caplog.at_level("WARNING"):
        with pytest.raises(Exception, match="Scraper not found"):
            _scraper("acme").get_scraper(LINK)
    assert "acme" in caplog.text and "missing dependency" in caplog.text


def test_plugin_resolving_to_non_class_is_skipped_with_a_warning(installed, caplog):
    installed(FakeEntryPoint("acme", "demo"))
    with caplog.at_level("WARNING"):
        with pytest.raises(Exception, match="Scraper not found"):
            _scraper("acme").get_scraper(LINK)
    assert "acme" in caplog.text and "not a scraper class" in caplog.text


def test_plugin_scraper_extracts_content_end_to_end(installed):
    installed(FakeEntryPoint("acme", AcmeScraper))
    scraper = Scraper(
        urls=[LINK], user_agent="ua", scraper="acme", worker_pool=WorkerPool(max_workers=1)
    )
    results = asyncio.run(scraper.run())
    assert len(results) == 1
    assert results[0]["url"] == LINK
    assert results[0]["title"] == "Acme title"
    assert results[0]["raw_content"].startswith("# Acme")


def test_real_entry_point_lookup_returns_nothing_for_unregistered_name():
    assert scraper_module._load_plugin_scraper("gptr-test-no-such-plugin") is None
