"""Regression tests: researcher.headers must reach retrievers that accept them."""

from __future__ import annotations

import json
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock
from urllib.parse import parse_qs, urlsplit

import pytest

from gpt_researcher import GPTResearcher
from gpt_researcher.actions import query_processing
from gpt_researcher.retrievers.crw import crw as crw_module
from gpt_researcher.retrievers.google import google as google_module
from gpt_researcher.retrievers.groundroute import groundroute as groundroute_module
from gpt_researcher.retrievers.tavily import tavily_search as tavily_module
from gpt_researcher.skills import researcher as researcher_module
from gpt_researcher.utils.research_cache import ResearchCache


def _mock_response(payload):
    response = MagicMock(status_code=200, is_redirect=False, text=json.dumps(payload))
    response.json.return_value = payload
    response.raise_for_status.return_value = None
    return response


def _google_mock(link: str, title: str = "Hit", snippet: str = "ok") -> MagicMock:
    payload = {"items": [{"title": title, "link": link, "snippet": snippet}]}
    return MagicMock(return_value=_mock_response(payload))


def _google_researcher(monkeypatch, query: str, key: str, cx: str, **extra):
    monkeypatch.delenv("GOOGLE_API_KEY", raising=False)
    monkeypatch.delenv("GOOGLE_CX_KEY", raising=False)
    headers = {"retriever": "google", "google_api_key": key, "google_cx_key": cx}
    return GPTResearcher(query=query, headers=headers, verbose=False, **extra)


@pytest.mark.asyncio
async def test_quick_search_forwards_headers_to_google_retriever(monkeypatch):
    mock_get = _google_mock(
        "https://example.com/climate", "Climate Report", "Measured warming trends."
    )
    monkeypatch.setattr(google_module.requests, "get", mock_get)
    researcher = _google_researcher(
        monkeypatch, "climate data", "req-google-key", "req-google-cx"
    )

    results = await researcher.quick_search("climate data")

    assert results == [
        {
            "title": "Climate Report",
            "href": "https://example.com/climate",
            "body": "Measured warming trends.",
        }
    ]
    params = parse_qs(urlsplit(mock_get.call_args.args[0]).query)
    assert params["key"] == ["req-google-key"]
    assert params["cx"] == ["req-google-cx"]


@pytest.mark.asyncio
async def test_quick_search_forwards_headers_to_tavily_overriding_env(monkeypatch):
    monkeypatch.setenv("TAVILY_API_KEY", "env-tavily-key")
    payload = {
        "results": [{"url": "https://example.com/battery", "content": "Improved."}]
    }
    mock_post = MagicMock(return_value=_mock_response(payload))
    monkeypatch.setattr(tavily_module.requests, "post", mock_post)

    researcher = GPTResearcher(
        query="solid state batteries",
        headers={"retriever": "tavily", "tavily_api_key": "req-tavily-key"},
        verbose=False,
    )
    results = await researcher.quick_search("solid state batteries")

    assert results == [{"href": "https://example.com/battery", "body": "Improved."}]
    assert json.loads(mock_post.call_args.kwargs["data"])["api_key"] == "req-tavily-key"


@pytest.mark.asyncio
async def test_quick_search_forwards_headers_to_crw_and_groundroute(monkeypatch):
    monkeypatch.delenv("CRW_API_KEY", raising=False)
    monkeypatch.delenv("CRW_API_URL", raising=False)
    monkeypatch.delenv("GROUNDROUTE_API_KEY", raising=False)

    crw_payload = {
        "success": True,
        "data": [{"url": "https://example.com/crw", "description": "CRW result"}],
    }
    crw_post = MagicMock(return_value=_mock_response(crw_payload))
    monkeypatch.setattr(crw_module.requests, "post", crw_post)
    crw_researcher = GPTResearcher(
        query="rust runtimes",
        headers={
            "retriever": "crw",
            "crw_api_key": "req-crw-key",
            "crw_api_url": "https://selfhosted.crw.test/api/",
        },
        verbose=False,
    )
    assert await crw_researcher.quick_search("rust runtimes") == [
        {"href": "https://example.com/crw", "body": "CRW result"}
    ]
    assert crw_post.call_args.args[0] == "https://selfhosted.crw.test/api/v1/search"
    assert crw_post.call_args.kwargs["headers"]["Authorization"] == "Bearer req-crw-key"

    gr_payload = {
        "results": [{"url": "https://example.com/gr", "snippet": "GroundRoute result"}]
    }
    gr_post = MagicMock(return_value=_mock_response(gr_payload))
    monkeypatch.setattr(groundroute_module.requests, "post", gr_post)
    gr_researcher = GPTResearcher(
        query="rust runtimes",
        headers={"retriever": "groundroute", "groundroute_api_key": "req-gr-key"},
        verbose=False,
    )
    assert await gr_researcher.quick_search("rust runtimes") == [
        {"href": "https://example.com/gr", "body": "GroundRoute result"}
    ]
    assert gr_post.call_args.kwargs["headers"]["Authorization"] == "Bearer req-gr-key"


@pytest.mark.asyncio
async def test_research_conductor_forwards_headers_for_subqueries_and_initial_results(
    monkeypatch,
):
    mock_get = _google_mock("https://example.com/fusion", "Fusion", "Net gain.")
    monkeypatch.setattr(google_module.requests, "get", mock_get)
    researcher = _google_researcher(
        monkeypatch, "fusion energy", "req-subquery-key", "req-subquery-cx"
    )

    urls, prefetched = await researcher.research_conductor._search_relevant_source_urls(
        "tokamak milestone"
    )
    assert urls == ["https://example.com/fusion"]
    assert prefetched == []
    params = parse_qs(urlsplit(mock_get.call_args.args[0]).query)
    assert params["key"] == ["req-subquery-key"]
    assert params["cx"] == ["req-subquery-cx"]

    # Reusing initial planning results instantiates the retriever to inspect
    # requires_scraping without issuing another HTTP search.
    init_urls, _ = await researcher.research_conductor._search_relevant_source_urls(
        "fusion energy",
        initial_results=[{"href": "https://example.com/initial", "body": "snippet"}],
    )
    assert init_urls == ["https://example.com/initial"]
    assert mock_get.call_count == 1


@pytest.mark.asyncio
async def test_retrievers_without_headers_parameter_work_alongside_header_retrievers(
    monkeypatch,
):
    monkeypatch.setattr(
        google_module.requests, "get", _google_mock("https://example.com/google-hit")
    )

    class NoHeadersRetriever:
        def __init__(self, query, query_domains=None):
            self.query = query
            self.query_domains = query_domains

        def search(self, max_results=5):
            return [{"href": "https://example.com/no-headers", "body": "ok"}]

    researcher = _google_researcher(monkeypatch, "mixed", "req-key", "req-cx")
    researcher.retrievers = [google_module.GoogleSearch, NoHeadersRetriever]
    expected = {"https://example.com/google-hit", "https://example.com/no-headers"}

    quick_results = await researcher.quick_search("mixed", all_retrievers=True)
    assert {item["href"] for item in quick_results} == expected

    urls, _ = await researcher.research_conductor._search_relevant_source_urls("mixed")
    assert set(urls) == expected


@pytest.mark.asyncio
async def test_headers_are_shallow_copied_before_retriever_init():
    class MutatingRetriever:
        def __init__(self, query, headers=None, query_domains=None):
            self.token = headers.pop("token") if headers else None

        def search(self, max_results=5):
            return [{"href": f"https://example.com/{self.token}", "body": "ok"}]

    researcher = SimpleNamespace(headers={"token": "secret"}, research_cache=None)
    first = await query_processing.get_search_results(
        "q", MutatingRetriever, researcher=researcher
    )
    second = await query_processing.get_search_results(
        "q", MutatingRetriever, researcher=researcher
    )

    assert first == [{"href": "https://example.com/secret", "body": "ok"}]
    assert second == first
    assert researcher.headers == {"token": "secret"}


@pytest.mark.asyncio
async def test_research_cache_isolates_per_request_header_api_keys(
    monkeypatch, tmp_path
):
    monkeypatch.delenv("TAVILY_API_KEY", raising=False)
    cache = ResearchCache(tmp_path)
    calls: list[str] = []

    def fake_post(url, data, headers, timeout):
        api_key = json.loads(data)["api_key"]
        calls.append(api_key)
        return _mock_response(
            {"results": [{"url": f"https://example.com/{api_key}", "content": "ok"}]}
        )

    monkeypatch.setattr(tavily_module.requests, "post", fake_post)
    tenant_a = SimpleNamespace(
        headers={"tavily_api_key": "key-a"}, research_cache=cache
    )
    tenant_b = SimpleNamespace(
        headers={"tavily_api_key": "key-b"}, research_cache=cache
    )

    res_a1 = await query_processing.get_search_results(
        "shared query", tavily_module.TavilySearch, researcher=tenant_a
    )
    res_b1 = await query_processing.get_search_results(
        "shared query", tavily_module.TavilySearch, researcher=tenant_b
    )
    res_a2 = await query_processing.get_search_results(
        "shared query", tavily_module.TavilySearch, researcher=tenant_a
    )

    assert res_a1 == [{"href": "https://example.com/key-a", "body": "ok"}]
    assert res_b1 == [{"href": "https://example.com/key-b", "body": "ok"}]
    assert res_a2 == res_a1
    assert calls == ["key-a", "key-b"]


@pytest.mark.asyncio
async def test_get_search_results_forwards_headers_to_mcp_retriever():
    captured = {}

    class FakeMCPRetriever:
        def __init__(self, query, headers=None, query_domains=None, researcher=None):
            captured["headers"] = headers
            captured["researcher"] = researcher

        def search(self, max_results=5):
            return [{"href": "mcp://tool/0", "body": "ok"}]

    researcher = SimpleNamespace(headers={"x-tenant": "acme"}, research_cache=None)
    results = await query_processing.get_search_results(
        "q", FakeMCPRetriever, researcher=researcher
    )

    assert results == [{"href": "mcp://tool/0", "body": "ok"}]
    assert captured["headers"] == {"x-tenant": "acme"}
    assert captured["researcher"] is researcher


@pytest.mark.asyncio
async def test_conduct_research_forwards_headers_across_planning_and_subqueries(
    monkeypatch,
):
    mock_get = _google_mock("https://example.com/geo", "Geothermal", "Output.")
    monkeypatch.setattr(google_module.requests, "get", mock_get)
    monkeypatch.setattr(
        researcher_module,
        "plan_research_outline",
        AsyncMock(return_value=["enhanced geothermal cost"]),
    )
    researcher = _google_researcher(
        monkeypatch,
        "geothermal plants",
        "req-e2e-key",
        "req-e2e-cx",
        agent="Energy Agent",
        role="Energy analyst",
    )
    monkeypatch.setattr(
        researcher.scraper_manager,
        "browse_urls",
        AsyncMock(
            side_effect=lambda urls: [
                {"url": url, "raw_content": "Geothermal capacity expanded in 2026."}
                for url in urls
            ]
        ),
    )
    monkeypatch.setattr(
        researcher.context_manager,
        "get_similar_content_by_query",
        AsyncMock(return_value="Geothermal capacity expanded in 2026."),
    )

    context = await researcher.conduct_research()

    assert "Geothermal capacity expanded in 2026." in context
    assert "https://example.com/geo" in researcher.visited_urls
    assert mock_get.call_count >= 2
    for call in mock_get.call_args_list:
        params = parse_qs(urlsplit(call.args[0]).query)
        assert params["key"] == ["req-e2e-key"]
        assert params["cx"] == ["req-e2e-cx"]


@pytest.mark.asyncio
async def test_instantiate_retriever_respects_signature_kinds_and_header_types():
    received = []

    class KeywordOnlyHeadersRetriever:
        def __init__(self, query, *, headers=None, query_domains=None):
            received.append(("kwonly", query, headers, query_domains))

        def search(self, max_results=5):
            return []

    class PositionalOnlyHeadersRetriever:
        def __init__(self, query, headers=None, /, query_domains=None):
            received.append(("posonly", query, headers, query_domains))

        def search(self, max_results=5):
            return []

    class VarKwargsRetriever:
        def __init__(self, query, query_domains=None, **kwargs):
            received.append(("varkw", query, "headers" in kwargs, query_domains))

        def search(self, max_results=5):
            return []

    for query, cls, headers in (
        ("q1", KeywordOnlyHeadersRetriever, {}),
        ("q2", KeywordOnlyHeadersRetriever, "bad"),
        ("q3", KeywordOnlyHeadersRetriever, {"k": "v"}),
        ("q4", PositionalOnlyHeadersRetriever, {"k": "v"}),
        ("q5", VarKwargsRetriever, {"k": "v"}),
    ):
        researcher = SimpleNamespace(headers=headers, research_cache=None)
        await query_processing.get_search_results(query, cls, researcher=researcher)

    assert received == [
        ("kwonly", "q1", None, None),
        ("kwonly", "q2", None, None),
        ("kwonly", "q3", {"k": "v"}, None),
        ("posonly", "q4", None, None),
        ("varkw", "q5", False, None),
    ]
