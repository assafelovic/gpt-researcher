"""Opt-in on-disk research cache for search results and scraped pages."""

import json
import os
import threading
from concurrent.futures import ThreadPoolExecutor
from types import SimpleNamespace
from typing import ClassVar
from unittest.mock import AsyncMock

import pytest

from gpt_researcher.actions import query_processing
from gpt_researcher.config import Config
from gpt_researcher.skills import browser as browser_module
from gpt_researcher.skills import researcher as researcher_module
from gpt_researcher.skills.browser import BrowserManager
from gpt_researcher.skills.researcher import ResearchConductor
from gpt_researcher.utils import research_cache as research_cache_module
from gpt_researcher.utils.research_cache import (
    SEARCH_NAMESPACE,
    ResearchCache,
    cached_retriever_search,
)


class FakeClock:
    def __init__(self, now=1_000_000.0):
        self.now = now

    def __call__(self):
        return self.now


def _entry_files(directory):
    return sorted(
        os.path.join(root, name)
        for root, _, names in os.walk(directory)
        for name in names
    )


# --------------------------------------------------------------- core store


def test_round_trip_and_stats(tmp_path):
    cache = ResearchCache(tmp_path)
    results = [{"href": "https://example.com/a", "body": "snippet"}]

    assert cache.get_search_results("TavilySearch", "q", ["b.com", "a.com"], 5) is None
    assert cache.set_search_results("TavilySearch", "q", ["b.com", "a.com"], 5, results)
    # Domain order and duplicates don't change the key.
    assert cache.get_search_results("TavilySearch", "q", ["a.com", "b.com", "a.com"], 5) == results

    assert cache.stats == {
        "search_hits": 1,
        "search_misses": 1,
        "scrape_hits": 0,
        "scrape_misses": 0,
        "writes": 1,
        "write_errors": 0,
    }


@pytest.mark.parametrize(
    "other",
    [
        ("SerperSearch", "q", None, 5),
        ("TavilySearch", "other q", None, 5),
        ("TavilySearch", "q", ["example.com"], 5),
        ("TavilySearch", "q", None, 10),
    ],
)
def test_search_key_covers_every_input(tmp_path, other):
    cache = ResearchCache(tmp_path)
    cache.set_search_results("TavilySearch", "q", None, 5, [{"href": "u"}])

    assert cache.get_search_results(*other) is None


def test_file_names_do_not_leak_queries_or_urls(tmp_path):
    cache = ResearchCache(tmp_path)
    cache.set_search_results("TavilySearch", "secret project name", None, 5, [{"href": "u"}])
    cache.set_scraped_page("bs", {"url": "https://intranet.example/x", "raw_content": "body"})

    paths = _entry_files(tmp_path)
    assert len(paths) == 2
    for path in paths:
        assert "secret" not in path and "intranet" not in path
        assert os.path.basename(path).endswith(".json")
        # Plain JSON, never pickle.
        with open(path, encoding="utf-8") as fh:
            json.load(fh)


def test_entries_expire_after_ttl(tmp_path):
    clock = FakeClock()
    cache = ResearchCache(tmp_path, ttl_seconds=60, clock=clock)
    cache.set_search_results("R", "q", None, 5, [{"href": "u"}])

    clock.now += 60
    assert cache.get_search_results("R", "q", None, 5) is not None
    clock.now += 1
    assert cache.get_search_results("R", "q", None, 5) is None


def test_zero_ttl_never_expires(tmp_path):
    clock = FakeClock()
    cache = ResearchCache(tmp_path, ttl_seconds=0, clock=clock)
    cache.set_search_results("R", "q", None, 5, [{"href": "u"}])

    clock.now += 10 * 365 * 86_400
    assert cache.get_search_results("R", "q", None, 5) == [{"href": "u"}]


def test_read_only_mode_never_writes(tmp_path):
    ResearchCache(tmp_path).set_search_results("R", "q", None, 5, [{"href": "old"}])
    cache = ResearchCache(tmp_path, mode="read_only")

    assert cache.set_search_results("R", "q2", None, 5, [{"href": "new"}]) is False
    assert cache.get_search_results("R", "q", None, 5) == [{"href": "old"}]
    assert cache.get_search_results("R", "q2", None, 5) is None
    assert cache.stats["writes"] == 0


def test_refresh_mode_ignores_and_overwrites(tmp_path):
    ResearchCache(tmp_path).set_search_results("R", "q", None, 5, [{"href": "old"}])
    refresh = ResearchCache(tmp_path, mode="refresh")

    assert refresh.get_search_results("R", "q", None, 5) is None
    assert refresh.set_search_results("R", "q", None, 5, [{"href": "new"}])
    assert ResearchCache(tmp_path).get_search_results("R", "q", None, 5) == [{"href": "new"}]


@pytest.mark.parametrize("results", [[], None, "text", [{"href": "u"}, "not a dict"]])
def test_empty_or_malformed_search_results_are_not_cached(tmp_path, results):
    cache = ResearchCache(tmp_path)

    assert cache.set_search_results("R", "q", None, 5, results) is False
    assert _entry_files(tmp_path) == []


@pytest.mark.parametrize(
    "row",
    [
        {"url": "https://e.com", "raw_content": None},
        {"url": "https://e.com", "raw_content": ""},
        {"url": "", "raw_content": "body"},
        "not a dict",
    ],
)
def test_failed_scrapes_are_not_cached(tmp_path, row):
    cache = ResearchCache(tmp_path)

    assert cache.set_scraped_page("bs", row) is False
    assert _entry_files(tmp_path) == []


def test_scrape_key_includes_scraper_backend(tmp_path):
    cache = ResearchCache(tmp_path)
    row = {"url": "https://e.com", "raw_content": "body", "image_urls": None, "title": None, "extra": 1}

    assert cache.set_scraped_page("bs", row)
    assert cache.get_scraped_page("bs", "https://e.com") == {
        "url": "https://e.com",
        "raw_content": "body",
        "image_urls": [],
        "title": "",
    }
    assert cache.get_scraped_page("firecrawl", "https://e.com") is None


def test_corrupt_entries_are_misses_and_get_pruned(tmp_path):
    cache = ResearchCache(tmp_path)
    cache.set_search_results("R", "q", None, 5, [{"href": "u"}])
    (path,) = _entry_files(tmp_path)
    with open(path, "w", encoding="utf-8") as fh:
        fh.write("{not json")

    assert cache.get_search_results("R", "q", None, 5) is None
    assert cache.prune_expired() == 1
    assert _entry_files(tmp_path) == []


def test_prune_expired_keeps_fresh_entries_and_clear_removes_all(tmp_path):
    clock = FakeClock()
    cache = ResearchCache(tmp_path, ttl_seconds=60, clock=clock)
    cache.set_search_results("R", "old", None, 5, [{"href": "u"}])
    clock.now += 120
    cache.set_search_results("R", "new", None, 5, [{"href": "u"}])
    cache.set_scraped_page("bs", {"url": "https://e.com", "raw_content": "body"})

    assert cache.prune_expired() == 1
    assert cache.get_search_results("R", "new", None, 5) is not None
    assert cache.clear() == 2
    assert _entry_files(tmp_path) == []


def test_write_failure_is_counted_not_raised(tmp_path):
    blocker = tmp_path / "not-a-dir"
    blocker.write_text("file in the way")
    cache = ResearchCache(blocker)

    assert cache.set_search_results("R", "q", None, 5, [{"href": "u"}]) is False
    assert cache.stats["write_errors"] == 1


def test_failed_replacement_preserves_old_entry_and_allows_next_write(tmp_path, monkeypatch):
    cache = ResearchCache(tmp_path)
    key = ("R", "q", None, 5)
    old, new = [{"href": "old"}], [{"href": "new"}]
    assert cache.set_search_results(*key, old)

    def denied(source, destination):
        raise PermissionError("cannot replace cache entry")

    with monkeypatch.context() as patch:
        patch.setattr(os, "replace", denied)
        assert cache.set_search_results(*key, new) is False

    assert cache.stats["write_errors"] == 1
    assert not list(tmp_path.rglob("*.tmp"))
    assert cache.get_search_results(*key) == old
    assert cache.set_search_results(*key, new)
    assert cache.get_search_results(*key) == new


def test_non_json_values_are_skipped(tmp_path):
    cache = ResearchCache(tmp_path)

    assert cache.set_search_results("R", "q", None, 5, [{"href": object()}]) is False
    assert cache.stats["write_errors"] == 1
    assert [p for p in _entry_files(tmp_path) if not p.endswith(".tmp")] == []


def test_no_temp_files_left_behind(tmp_path):
    cache = ResearchCache(tmp_path)
    for i in range(5):
        cache.set_search_results("R", f"q{i}", None, 5, [{"href": "u"}])

    assert all(p.endswith(".json") for p in _entry_files(tmp_path))
    assert {os.path.basename(os.path.dirname(os.path.dirname(p))) for p in _entry_files(tmp_path)} == {
        SEARCH_NAMESPACE
    }


@pytest.mark.parametrize("kwargs", [{"mode": "sometimes"}, {"ttl_seconds": -1}])
def test_invalid_settings_raise(tmp_path, kwargs):
    with pytest.raises(ValueError, match="RESEARCH_CACHE_"):
        ResearchCache(tmp_path, **kwargs)


def test_unknown_namespace_raises(tmp_path):
    cache = ResearchCache(tmp_path)
    with pytest.raises(ValueError):
        cache.get("llm", {})


# ------------------------------------------------------------------- config


def test_disabled_by_default(monkeypatch):
    monkeypatch.delenv("RESEARCH_CACHE_DIR", raising=False)

    assert ResearchCache.from_config(Config()) is None


def test_from_config_reads_env(monkeypatch, tmp_path):
    monkeypatch.setenv("RESEARCH_CACHE_DIR", str(tmp_path))
    monkeypatch.setenv("RESEARCH_CACHE_TTL", "0")
    monkeypatch.setenv("RESEARCH_CACHE_MODE", "READ_ONLY")

    cache = ResearchCache.from_config(Config())

    assert cache.directory == tmp_path
    assert cache.ttl_seconds == 0
    assert cache.mode == "read_only"


@pytest.mark.parametrize("value", ["", "none", "   "])
def test_blank_dir_disables(monkeypatch, value):
    monkeypatch.setenv("RESEARCH_CACHE_DIR", value)

    assert ResearchCache.from_config(Config()) is None


def test_from_config_expands_user(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path))
    cfg = SimpleNamespace(research_cache_dir="~/gptr-cache", research_cache_ttl=10, research_cache_mode=None)

    cache = ResearchCache.from_config(cfg)

    assert cache.directory == tmp_path / "gptr-cache"
    assert cache.mode == "read_write"


# ----------------------------------------------------------------- searches


class CountingRetriever:
    calls: ClassVar[list[tuple[str, int]]] = []

    def __init__(self, query, query_domains=None, **_):
        self.query = query

    def search(self, max_results=5):
        CountingRetriever.calls.append((self.query, max_results))
        return [{"href": f"https://e.com/{self.query}", "body": "b"}]


@pytest.fixture(autouse=True)
def _reset_counting_retriever():
    CountingRetriever.calls = []


async def test_single_use_domains_do_not_populate_unfiltered_search(tmp_path):
    cache = ResearchCache(tmp_path)

    async def search(domains):
        return await cached_retriever_search(
            CountingRetriever("q"), CountingRetriever, "q", domains, 5, cache
        )

    await search(iter(["example.org"]))
    await search(None)
    assert len(CountingRetriever.calls) == 2

    await search(["example.org"])
    assert len(CountingRetriever.calls) == 2


async def test_get_search_results_uses_cache(tmp_path):
    researcher = SimpleNamespace(research_cache=ResearchCache(tmp_path))

    first = await query_processing.get_search_results(
        "q", CountingRetriever, ["e.com"], researcher=researcher, max_results=3
    )
    second = await query_processing.get_search_results(
        "q", CountingRetriever, ["e.com"], researcher=researcher, max_results=3
    )

    assert first == second
    assert CountingRetriever.calls == [("q", 3)]
    assert researcher.research_cache.stats["search_hits"] == 1


async def test_get_search_results_without_cache_is_unchanged():
    for researcher in (None, SimpleNamespace()):
        await query_processing.get_search_results("q", CountingRetriever, researcher=researcher)

    assert CountingRetriever.calls == [("q", 5), ("q", 5)]


async def test_mcp_retrievers_are_never_cached(tmp_path):
    class MCPRetriever(CountingRetriever):
        pass

    cache = ResearchCache(tmp_path)
    for _ in range(2):
        await cached_retriever_search(MCPRetriever("q"), MCPRetriever, "q", None, 5, cache)

    assert len(CountingRetriever.calls) == 2
    assert _entry_files(tmp_path) == []


async def test_empty_search_is_retried_next_time(tmp_path):
    class EmptyRetriever(CountingRetriever):
        def search(self, max_results=5):
            CountingRetriever.calls.append((self.query, max_results))
            return []

    cache = ResearchCache(tmp_path)
    for _ in range(2):
        await cached_retriever_search(EmptyRetriever("q"), EmptyRetriever, "q", None, 5, cache)

    assert len(CountingRetriever.calls) == 2


async def test_conductor_search_uses_cache(tmp_path, monkeypatch):
    monkeypatch.setattr(researcher_module, "stream_output", AsyncMock())
    researcher = SimpleNamespace(
        retrievers=[CountingRetriever],
        cfg=SimpleNamespace(max_search_results_per_query=4),
        research_cache=ResearchCache(tmp_path),
        visited_urls=set(),
        verbose=False,
        websocket=None,
        research_observer=None,
        add_research_sources=lambda *_: None,
    )
    conductor = ResearchConductor(researcher)

    urls_first, _ = await conductor._search_relevant_source_urls("sub q", ["e.com"])
    researcher.visited_urls.clear()
    urls_second, _ = await conductor._search_relevant_source_urls("sub q", ["e.com"])

    assert urls_first == urls_second == ["https://e.com/sub q"]
    assert CountingRetriever.calls == [("sub q", 4)]


# ------------------------------------------------------------------ scraping


def _browser(tmp_path, observer=None, cache=True):
    sources = []
    images = []
    researcher = SimpleNamespace(
        cfg=SimpleNamespace(max_scraper_workers=2, scraper_rate_limit_delay=0.0, scraper="bs"),
        verbose=False,
        websocket=None,
        research_observer=observer,
        research_cache=ResearchCache(tmp_path) if cache else None,
        add_research_sources=sources.extend,
        add_research_images=images.extend,
        get_research_images=lambda: images,
        research_images=images,
    )
    return BrowserManager(researcher), researcher, sources


def _row(url):
    return {
        "url": url,
        "raw_content": f"content of {url}",
        "image_urls": [{"url": f"{url}/img.png", "score": 3}],
        "title": url,
    }


async def test_browse_urls_serves_cached_pages_and_scrapes_the_rest(tmp_path, monkeypatch):
    scraped_batches = []

    async def fake_scrape_urls(urls, cfg, worker_pool, event_handler=None):
        scraped_batches.append(list(urls))
        rows = [_row(u) for u in urls if "broken" not in u]
        return rows, [img for r in rows for img in r["image_urls"]]

    monkeypatch.setattr(browser_module, "scrape_urls", fake_scrape_urls)
    monkeypatch.setattr(browser_module, "get_image_hash", lambda url: url)
    events = []
    manager, researcher, sources = _browser(tmp_path, observer=lambda e, **f: events.append((e, f)))

    first = await manager.browse_urls(["https://a", "https://b", "https://broken"])
    second = await manager.browse_urls(["https://c", "https://b", "https://a", "https://broken"])

    assert scraped_batches == [
        ["https://a", "https://b", "https://broken"],
        # Failed pages are not cached, so they are retried.
        ["https://c", "https://broken"],
    ]
    assert [r["url"] for r in first] == ["https://a", "https://b"]
    # Rows keep the requested order, mixing cached and fresh pages.
    assert [r["url"] for r in second] == ["https://c", "https://b", "https://a"]
    assert second[1] == _row("https://b")
    assert [e for e, _ in events] == ["fetch_cached", "fetch_cached"]
    assert events[0][1] == {
        "url": "https://b",
        "scraper": "bs",
        "content_length": len("content of https://b"),
    }
    assert len(sources) == 5
    assert researcher.research_cache.stats["scrape_hits"] == 2


async def test_browse_urls_skips_scraper_when_everything_is_cached(tmp_path, monkeypatch):
    scrape = AsyncMock(return_value=([], []))
    monkeypatch.setattr(browser_module, "scrape_urls", scrape)
    manager, researcher, _ = _browser(tmp_path)
    researcher.research_cache.set_scraped_page("bs", _row("https://a"))

    rows = await manager.browse_urls(["https://a"])

    assert rows == [_row("https://a")]
    scrape.assert_not_awaited()


async def test_browse_urls_without_cache_is_unchanged(tmp_path, monkeypatch):
    scrape = AsyncMock(return_value=([_row("https://a")], []))
    monkeypatch.setattr(browser_module, "scrape_urls", scrape)
    manager, _, _ = _browser(tmp_path, cache=False)

    for _ in range(2):
        await manager.browse_urls(["https://a"])

    assert scrape.await_count == 2
    assert _entry_files(tmp_path) == []


# ------------------------------------------------------------------- agent


def test_gpt_researcher_builds_cache_from_config(monkeypatch, tmp_path):
    from gpt_researcher import GPTResearcher

    monkeypatch.delenv("RESEARCH_CACHE_DIR", raising=False)
    assert GPTResearcher(query="q").get_research_cache_stats() == {}

    monkeypatch.setenv("RESEARCH_CACHE_DIR", str(tmp_path))
    researcher = GPTResearcher(query="q")
    assert researcher.research_cache.directory == tmp_path
    assert researcher.get_research_cache_stats()["writes"] == 0

    monkeypatch.setenv("RESEARCH_CACHE_MODE", "sometimes")
    with pytest.raises(ValueError, match="RESEARCH_CACHE_MODE"):
        GPTResearcher(query="q")


# ------------------------------------------------- shared directory (#2436)


async def test_independent_researchers_share_one_cache_directory(monkeypatch, tmp_path):
    """A second run reuses the first run's results until the domain filter changes."""
    from gpt_researcher import GPTResearcher

    searches = []
    scraped = []

    class OfflineRetriever:
        requires_scraping = True

        def __init__(self, query, query_domains=None, **_):
            self.query = query
            self.query_domains = list(query_domains or [])

        def search(self, max_results=5):
            searches.append((self.query, self.query_domains))
            return [
                {"href": f"https://{domain}/page", "body": "snippet"}
                for domain in self.query_domains
            ]

    async def fake_scrape_urls(urls, cfg, worker_pool, event_handler=None):
        scraped.append(list(urls))
        return [{**_row(url), "image_urls": []} for url in urls], []

    monkeypatch.setattr(browser_module, "scrape_urls", fake_scrape_urls)
    monkeypatch.setenv("RESEARCH_CACHE_DIR", str(tmp_path))
    monkeypatch.delenv("RESEARCH_CACHE_TTL", raising=False)
    monkeypatch.delenv("RESEARCH_CACHE_MODE", raising=False)

    async def run(domains):
        # A new researcher each time: only the directory is shared.
        researcher = GPTResearcher(query="q", query_domains=domains, verbose=False)
        researcher.retrievers = [OfflineRetriever]
        rows = await researcher.research_conductor._scrape_data_by_urls(
            "sub q", researcher.query_domains
        )
        return rows, researcher.get_research_cache_stats()

    first, first_stats = await run(["a.com"])
    assert [row["url"] for row in first] == ["https://a.com/page"]
    assert first_stats["search_hits"] == first_stats["scrape_hits"] == 0
    assert first_stats["writes"] == 2

    second, second_stats = await run(["a.com"])
    assert second == first
    assert searches == [("sub q", ["a.com"])]
    assert scraped == [["https://a.com/page"]]
    assert second_stats["search_hits"] == second_stats["scrape_hits"] == 1
    assert second_stats["writes"] == 0

    other, other_stats = await run(["b.com"])
    assert [row["url"] for row in other] == ["https://b.com/page"]
    assert searches == [("sub q", ["a.com"]), ("sub q", ["b.com"])]
    assert other_stats["search_hits"] == 0
    assert other_stats["search_misses"] == 1


def test_concurrent_writes_for_one_key_leave_one_complete_entry(tmp_path):
    writers = 8
    # Different sizes, so interleaved or partial writes would not parse or match.
    payloads = [
        [{"href": f"https://e.com/{n}", "body": str(n) * (50_000 * (n + 1))}]
        for n in range(writers)
    ]
    barrier = threading.Barrier(writers)

    def write(results):
        cache = ResearchCache(tmp_path)
        barrier.wait(timeout=30)
        for _ in range(10):
            assert cache.set_search_results("R", "q", ["e.com"], 5, results)
            # Other writers are still busy; a reader must never see a partial entry.
            assert cache.get_search_results("R", "q", ["e.com"], 5) in payloads

    with ThreadPoolExecutor(max_workers=writers) as pool:
        list(pool.map(write, payloads))

    # One entry, and no temp files.
    (path,) = _entry_files(tmp_path)
    assert path.endswith(".json")
    with open(path, encoding="utf-8") as fh:
        assert json.load(fh)["value"] in payloads
    assert ResearchCache(tmp_path).get_search_results("R", "q", ["e.com"], 5) in payloads


# ------------------------------------------------------- settings in the key


@pytest.mark.parametrize(
    ("name", "base_env", "variable"),
    [
        ("serper", {"SERPER_API_KEY": "k"}, "SERPER_REGION"),
        ("serper", {"SERPER_API_KEY": "k"}, "SERPER_LANGUAGE"),
        ("serper", {"SERPER_API_KEY": "k"}, "SERPER_TIME_RANGE"),
        ("serper", {"SERPER_API_KEY": "k"}, "SERPER_EXCLUDE_SITES"),
        ("serper", {"SERPER_API_KEY": "k"}, "SERPER_API_BASE"),
        ("serper", {"SERPER_API_KEY": "k"}, "SERPER_API_KEY"),
        ("searx", {"SEARX_URL": "http://a"}, "SEARX_URL"),
        ("custom", {"RETRIEVER_ENDPOINT": "http://a"}, "RETRIEVER_ENDPOINT"),
        ("custom", {"RETRIEVER_ENDPOINT": "http://a"}, "RETRIEVER_ARG_TENANT"),
        ("pubmed_central", {}, "PUBMED_DB"),
        ("pubmed_central", {}, "PUBMED_ARG_SORT"),
        ("google", {"GOOGLE_API_KEY": "k", "GOOGLE_CX_KEY": "a"}, "GOOGLE_CX_KEY"),
        ("crw", {}, "CRW_API_URL"),
    ],
)
async def test_changing_a_retriever_setting_misses(tmp_path, monkeypatch, name, base_env, variable):
    from gpt_researcher.actions.retriever import get_retriever

    for key, value in base_env.items():
        monkeypatch.setenv(key, value)
    retriever_class = get_retriever(name)
    searches = []

    def fake_search(self, max_results=5):
        searches.append(name)
        return [{"href": f"https://e.com/{len(searches)}"}]

    monkeypatch.setattr(retriever_class, "search", fake_search)
    researcher = SimpleNamespace(research_cache=ResearchCache(tmp_path))

    async def search():
        return await query_processing.get_search_results(
            "q", retriever_class, researcher=researcher, max_results=3
        )

    first = await search()
    assert await search() == first
    monkeypatch.setenv(variable, "changed-value")
    assert await search() != first
    assert len(searches) == 2


async def test_settings_held_by_a_client_object_are_part_of_the_key(tmp_path):
    class Client:
        def __init__(self, region):
            self.region = region
            self.lock = threading.Lock()

    class PluginRetriever(CountingRetriever):
        def __init__(self, query, region):
            super().__init__(query)
            self.client = Client(region)

    cache = ResearchCache(tmp_path)
    for region in ("us", "us", "kr"):
        await cached_retriever_search(
            PluginRetriever("q", region), PluginRetriever, "q", None, 5, cache
        )

    assert len(CountingRetriever.calls) == 2


async def test_retriever_can_opt_out(tmp_path):
    class Uncacheable(CountingRetriever):
        cacheable = False

    for _ in range(2):
        await cached_retriever_search(
            Uncacheable("q"), Uncacheable, "q", None, 5, ResearchCache(tmp_path)
        )

    assert len(CountingRetriever.calls) == 2
    assert _entry_files(tmp_path) == []


# ------------------------------------------------------- privacy and limits


async def test_credentials_are_never_written(tmp_path):
    class PrivateRetriever(CountingRetriever):
        def __init__(self, query, key):
            super().__init__(query)
            self.headers = {"Authorization": f"Bearer {key}"}

    cache = ResearchCache(tmp_path)
    await cached_retriever_search(
        PrivateRetriever("q", "sekret-a"), PrivateRetriever, "q", None, 5, cache
    )
    # Another user's key must not read the first user's results.
    await cached_retriever_search(
        PrivateRetriever("q", "sekret-b"), PrivateRetriever, "q", None, 5, cache
    )
    assert len(CountingRetriever.calls) == 2

    signed = "https://bucket.example/doc?signature=sekret-c"
    assert cache.set_scraped_page("bs", _row(signed) | {"raw_content": "body", "image_urls": [], "title": "t"})
    assert cache.get_scraped_page("bs", signed)["url"] == signed
    assert not cache.set_scraped_page("bs", _row("https://user:sekret-d@e.com/"))

    files = _entry_files(tmp_path)
    assert len(files) == 3
    for path in files:
        with open(path, encoding="utf-8") as fh:
            assert "sekret" not in fh.read()


def test_private_pages_are_not_served_once_private_urls_are_blocked(tmp_path, monkeypatch):
    cache = ResearchCache(tmp_path)
    monkeypatch.setenv("ALLOW_PRIVATE_URLS", "true")
    assert cache.set_scraped_page("bs", _row("http://10.0.0.5/wiki"))
    assert cache.get_scraped_page("bs", "http://10.0.0.5/wiki")

    monkeypatch.delenv("ALLOW_PRIVATE_URLS")
    assert cache.get_scraped_page("bs", "http://10.0.0.5/wiki") is None


@pytest.mark.skipif(os.name == "nt", reason="POSIX permissions")
def test_files_and_directories_are_private(tmp_path):
    root = tmp_path / "cache"
    old_umask = os.umask(0o022)
    try:
        ResearchCache(root).set_search_results("R", "q", None, 5, [{"href": "u"}])
    finally:
        os.umask(old_umask)

    (path,) = _entry_files(root)
    assert os.stat(path).st_mode & 0o777 == 0o600
    for directory, _, _ in os.walk(root):
        assert os.stat(directory).st_mode & 0o777 == 0o700


def test_oldest_entries_are_removed_above_the_size_limit(tmp_path):
    cache = ResearchCache(tmp_path, max_mb=0.1)
    for n in range(30):
        assert cache.set_search_results("R", f"q{n}", None, 5, [{"body": "x" * 10_000}])
        for path in _entry_files(tmp_path):
            os.utime(path, (os.stat(path).st_mtime - 10,) * 2)

    assert sum(os.path.getsize(p) for p in _entry_files(tmp_path)) <= 0.1 * 1024 * 1024 * 1.2
    assert cache.get_search_results("R", "q29", None, 5) is not None
    assert cache.get_search_results("R", "q0", None, 5) is None


def test_oversized_entries_are_neither_written_nor_read(tmp_path, monkeypatch):
    cache = ResearchCache(tmp_path)
    cache.set_search_results("R", "q", None, 5, [{"body": "x" * 5_000}])
    monkeypatch.setattr(research_cache_module, "MAX_ENTRY_BYTES", 1_000)

    assert cache.get_search_results("R", "q", None, 5) is None
    assert cache.set_search_results("R", "q2", None, 5, [{"body": "x" * 5_000}]) is False


@pytest.mark.parametrize(
    "damage",
    [
        lambda entry: b"[" * 200_000,
        lambda entry: b"\xff\xfe\x00",
        lambda entry: json.dumps({**entry, "created_at": float("nan")}).encode(),
        lambda entry: json.dumps({**entry, "created_at": 9e12}).encode(),
        lambda entry: json.dumps({**entry, "value": [None]}).encode(),
    ],
)
def test_damaged_search_entries_are_misses(tmp_path, damage):
    cache = ResearchCache(tmp_path)
    cache.set_search_results("R", "q", None, 5, [{"href": "u"}])
    (path,) = _entry_files(tmp_path)
    with open(path, "rb") as fh:
        entry = json.load(fh)
    with open(path, "wb") as fh:
        fh.write(damage(entry))

    assert cache.get_search_results("R", "q", None, 5) is None


def test_damaged_image_rows_are_misses(tmp_path):
    cache = ResearchCache(tmp_path)
    cache.set_scraped_page("bs", _row("https://a"))
    (path,) = _entry_files(tmp_path)
    with open(path, encoding="utf-8") as fh:
        entry = json.load(fh)
    entry["value"]["image_urls"] = [{"url": "https://a/img.png"}]
    with open(path, "w", encoding="utf-8") as fh:
        json.dump(entry, fh)

    assert cache.get_scraped_page("bs", "https://a") is None


async def test_unencodable_query_does_not_fail_the_search(tmp_path):
    cache = ResearchCache(tmp_path)

    results = await cached_retriever_search(
        CountingRetriever("\ud800"), CountingRetriever, "\ud800", None, 5, cache
    )

    assert results
