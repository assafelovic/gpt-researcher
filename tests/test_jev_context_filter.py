"""JevContextCompressor: ranking, thresholds, API handling and fallback."""

import asyncio
import contextlib
import gc
import json
import weakref
from types import SimpleNamespace

import httpx
import pytest

from gpt_researcher.context import jev_filter
from gpt_researcher.context.jev_filter import JevClient, JevContextCompressor, JevError


def _page(url, text):
    return {"url": url, "title": url, "raw_content": text}


def _long(word, n=40):
    return (f"{word} " * 120 + "\n\n") * n  # ~24k chars, well past the 8k shortcut


class FakeClient(JevClient):
    """Scores a chunk by the first word that appears in ``scores``."""

    def __init__(self, scores):
        self.api_key, self.model, self.input_tokens = "test", "jev-latest", 0
        self.scores, self.calls = scores, 0

    def session(self):
        return contextlib.nullcontext()

    async def score_relevance(self, client, query, passage):
        self.calls += 1
        self.input_tokens += 100
        return next((v for k, v in self.scores.items() if k in passage), 0.0)


def _run(coro):
    return asyncio.run(coro)


def test_keeps_best_scoring_chunks_above_threshold():
    pages = [_page("a", _long("filler")), _page("b", _long("answer")), _page("c", _long("background"))]
    client = FakeClient({"answer": 3.0, "background": 2.0, "filler": 0.4})
    context = _run(JevContextCompressor(pages, min_score=1.5, client=client).async_get_context("q", max_results=10))
    sources = [line for line in context.splitlines() if line.startswith("Source: ")]
    assert len(sources) == 10
    assert set(sources) == {"Source: b"}, "the directly answering page fills the budget first"
    assert "filler" not in context


def test_threshold_can_leave_context_empty():
    client = FakeClient({"filler": 0.2})
    context = _run(JevContextCompressor([_page("a", _long("filler"))], min_score=1.5, client=client)
                   .async_get_context("q", max_results=10))
    assert context == ""


def test_small_input_skips_the_api():
    client = FakeClient({})
    context = _run(JevContextCompressor([_page("a", "short page")], client=client).async_get_context("q"))
    assert client.calls == 0 and "short page" in context


def test_cost_is_reported_from_input_tokens():
    client = FakeClient({"answer": 3.0})
    costs = []
    _run(JevContextCompressor([_page("a", _long("answer"))], client=client)
         .async_get_context("q", cost_callback=costs.append))
    assert costs == [pytest.approx(client.calls * 100 / 1e6 * jev_filter.JEV_INPUT_PRICE_PER_MTOK)]


def test_shortcut_drops_blank_pages_without_scoring():
    client = FakeClient({})
    pages = [_page("blank", " \t"), _page("study", "  evidence")]
    context = _run(JevContextCompressor(pages, client=client).async_get_context("q"))
    assert client.calls == 0
    assert "blank" not in context
    assert "Source: study" in context and "  evidence" in context


def _transport(responses):
    """Serve the given (status, body) pairs in order and record requests."""
    seen = []

    def handler(request):
        seen.append(json.loads(request.content))
        status, body = responses[min(len(seen) - 1, len(responses) - 1)]
        return httpx.Response(status, json=body)

    return httpx.MockTransport(handler), seen


OK = {"answers": {"usefulness": {"type": "score", "score": 2.5}}, "usage": {"input_tokens": 42}}


def test_concurrent_scoring_releases_the_closed_event_loop(monkeypatch):
    monkeypatch.setenv("JEV_CONCURRENCY", "1")
    active = peak = 0

    async def handler(request):
        nonlocal active, peak
        active += 1
        peak = max(peak, active)
        await asyncio.sleep(0)  # Let the other client queue for the same slot.
        active -= 1
        return httpx.Response(200, json=OK)

    async def score():
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as http:
            scores = await asyncio.gather(
                JevClient(api_key="test").score_relevance(http, "q", "first"),
                JevClient(api_key="test").score_relevance(http, "q", "second"),
            )
            assert scores == [2.5, 2.5]
        return weakref.ref(asyncio.get_running_loop())

    loop_ref = asyncio.run(score())
    assert peak == 1
    gc.collect()
    assert loop_ref() is None


@pytest.mark.parametrize("failure", ["http", "cancelled_chunk", "cancel_during_cleanup"])
async def test_rank_drains_requests_before_closing_session(monkeypatch, failure):
    monkeypatch.setenv("JEV_CONCURRENCY", "2")
    started = asyncio.Event()
    release = asyncio.Event()
    requests = []
    closed_during_cleanup = []

    async def handler(request):
        if json.loads(request.content)["state"] == "slow":
            requests.append(asyncio.current_task())
            started.set()
            try:
                await release.wait()
            finally:
                if failure == "cancel_during_cleanup":
                    ranking.cancel()
                await asyncio.sleep(0)
                closed_during_cleanup.append(http.is_closed)
            return httpx.Response(200, json=OK)
        await started.wait()
        if failure == "cancelled_chunk":
            raise asyncio.CancelledError
        return httpx.Response(400, json={})

    http = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    client = JevClient(api_key="test")
    monkeypatch.setattr(client, "session", lambda: http)
    compressor = JevContextCompressor([], client=client)
    chunks = [SimpleNamespace(page_content=name) for name in ("slow", "fail")]
    monkeypatch.setattr(compressor, "_chunks", lambda: chunks)

    ranking = asyncio.create_task(compressor.rank("q"))
    try:
        error = JevError if failure == "http" else asyncio.CancelledError
        with pytest.raises(error):
            await asyncio.wait_for(ranking, timeout=5)
        assert closed_during_cleanup == [False]
        assert http.is_closed
    finally:
        release.set()
        await asyncio.gather(*requests, return_exceptions=True)


def _score_with(transport, monkeypatch):
    real_sleep = asyncio.sleep
    monkeypatch.setattr(jev_filter.asyncio, "sleep", lambda s: real_sleep(0))
    client = JevClient(api_key="k")

    async def go():
        async with httpx.AsyncClient(transport=transport) as http:
            return await client.score_relevance(http, "what is x?", "x is y")

    return client, _run(go())


def test_request_shape_and_success(monkeypatch):
    transport, seen = _transport([(200, OK)])
    client, score = _score_with(transport, monkeypatch)
    assert score == 2.5 and client.input_tokens == 42
    question = seen[0]["questions"]["usefulness"]
    assert seen[0]["state"] == "x is y" and question["type"] == "score"
    assert "what is x?" in question["instructions"] and len(question["criteria"]) == 4


@pytest.mark.parametrize("usage", [None, {"input_tokens": "unknown"}, {"input_tokens": []}])
def test_valid_score_survives_unusable_usage(monkeypatch, usage):
    transport, seen = _transport([(200, {**OK, "usage": usage})])
    client, score = _score_with(transport, monkeypatch)
    assert score == 2.5
    assert client.input_tokens == 0
    assert len(seen) == 1


@pytest.mark.parametrize("installed, expected", [
    ("1.2.3", "gpt-researcher/1.2.3"),
    (None, "gpt-researcher"),  # source checkout without the package installed, as in Docker
])
def test_user_agent_names_gpt_researcher(monkeypatch, installed, expected):
    def fake_version(name):
        assert name == "gpt-researcher"
        if installed is None:
            raise jev_filter.PackageNotFoundError(name)
        return installed

    monkeypatch.setattr(jev_filter, "version", fake_version)
    agents = []

    def handler(request):
        agents.append(request.headers["User-Agent"])
        return httpx.Response(200, json=OK)

    _score_with(httpx.MockTransport(handler), monkeypatch)
    assert agents == [expected]


def test_api_url_defaults_to_typesafe_systemone(monkeypatch):
    monkeypatch.delenv("TYPESAFE_BASE_URL", raising=False)
    client = JevClient(api_key="k")
    assert client.base_url == "https://api.typesafe.ai/v1"
    assert client.api_url == "https://api.typesafe.ai/v1/systemone"


def test_base_url_from_env_is_used(monkeypatch):
    urls = []

    def handler(request):
        urls.append(str(request.url))
        return httpx.Response(200, json=OK)

    monkeypatch.setenv("TYPESAFE_BASE_URL", "https://jev.internal.example/v1")
    client = JevClient(api_key="k")

    async def go():
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as http:
            return await client.score_relevance(http, "q", "p")

    assert _run(go()) == 2.5
    assert urls == ["https://jev.internal.example/v1/systemone"]


def test_explicit_base_url_beats_env(monkeypatch):
    monkeypatch.setenv("TYPESAFE_BASE_URL", "https://env.example/v1")
    client = JevClient(api_key="k", base_url="https://arg.example/v1")
    assert client.api_url == "https://arg.example/v1/systemone"


def test_trailing_slash_on_base_url(monkeypatch):
    monkeypatch.delenv("TYPESAFE_BASE_URL", raising=False)
    client = JevClient(api_key="k", base_url="https://proxy.example/v1/")
    assert client.api_url == "https://proxy.example/v1/systemone"


def test_retries_rate_limits(monkeypatch):
    transport, seen = _transport([(429, {}), (529, {}), (200, OK)])
    _, score = _score_with(transport, monkeypatch)
    assert score == 2.5 and len(seen) == 3


def test_auth_errors_are_not_retried(monkeypatch):
    transport, seen = _transport([(401, {"detail": "bad key"})])
    with pytest.raises(JevError):
        _score_with(transport, monkeypatch)
    assert len(seen) == 1


def test_malformed_response_is_a_jev_error(monkeypatch):
    transport, _ = _transport([(200, {"answers": {}})])
    with pytest.raises(JevError):
        _score_with(transport, monkeypatch)


def test_missing_key_is_a_jev_error(monkeypatch):
    monkeypatch.delenv("TYPESAFE_API_KEY", raising=False)
    with pytest.raises(JevError):
        JevClient()


def test_jev_without_a_key_falls_back_to_keyword_ranking_not_embeddings(monkeypatch):
    from gpt_researcher.prompts import PromptFamily
    from gpt_researcher.skills import context_manager as cm

    monkeypatch.delenv("TYPESAFE_API_KEY", raising=False)

    def no_embeddings():
        raise AssertionError("the fallback must not build embeddings")

    researcher = SimpleNamespace(
        verbose=False, websocket=None, kwargs={}, prompt_family=PromptFamily, add_costs=lambda c: None,
        cfg=SimpleNamespace(context_filter="jev"), memory=SimpleNamespace(get_embeddings=no_embeddings),
    )
    pages = [_page("a", _long("filler")), _page("b", _long("answer"))]
    context = _run(cm.ContextManager(researcher).get_similar_content_by_query("answer", pages))
    assert "Source: b" in context and "Source: a" not in context


@pytest.mark.parametrize("setting,key,expected", [
    ("auto", "k", "jev"),
    ("auto", None, "keyword"),
    (None, "k", "jev"),
    ("JEV", None, "jev"),
    ("embeddings", "k", "embeddings"),
    ("none", None, "none"),
    ("bogus", None, "keyword"),
    ("keyword", "k", "keyword"),
])
def test_resolve_context_filter(monkeypatch, setting, key, expected):
    if key:
        monkeypatch.setenv("TYPESAFE_API_KEY", key)
    else:
        monkeypatch.delenv("TYPESAFE_API_KEY", raising=False)
    from gpt_researcher.context.select import resolve_context_filter

    assert resolve_context_filter(setting) == expected


def test_none_filter_passes_every_page_without_embeddings():
    from gpt_researcher.prompts import PromptFamily
    from gpt_researcher.skills import context_manager as cm

    def no_embeddings():
        raise AssertionError("the none filter must not build embeddings")

    researcher = SimpleNamespace(
        verbose=False, websocket=None, kwargs={}, prompt_family=PromptFamily, add_costs=lambda c: None,
        cfg=SimpleNamespace(context_filter="none"), memory=SimpleNamespace(get_embeddings=no_embeddings),
    )
    long_page = "alpha " * 9000 + "\nFinal evidence from the long page."
    pages = [_page("a", long_page), _page("b", "beta " * 3000)]
    context = _run(cm.ContextManager(researcher).get_similar_content_by_query("q", pages))
    assert "Source: a" in context and "Source: b" in context
    assert long_page in context


def test_embeddings_are_built_only_when_used(monkeypatch):
    from gpt_researcher import agent

    built = []

    class CountingMemory:
        def __init__(self, *args, **kwargs):
            built.append(args)

    monkeypatch.setattr(agent, "Memory", CountingMemory)
    researcher = agent.GPTResearcher(query="q")
    assert built == [], "constructing a researcher must not build an embedding model"
    first = researcher.memory
    assert researcher.memory is first and len(built) == 1


def test_configured_limit_is_used_without_an_override():
    pages = [_page(f"p{i}", _long("answer")) for i in range(3)]
    context = _run(JevContextCompressor(pages, max_results=2, client=FakeClient({"answer": 3.0})).async_get_context("q"))
    assert context.count("Source: ") == 2


def test_explicit_limit_takes_precedence():
    pages = [_page(f"p{i}", _long("answer")) for i in range(3)]
    context = _run(JevContextCompressor(pages, max_results=1, client=FakeClient({"answer": 3.0}))
                   .async_get_context("q", max_results=3))
    assert context.count("Source: ") == 3


def test_scores_returned_before_a_failure_are_still_charged():
    class FailingClient(FakeClient):
        async def score_relevance(self, client, query, passage):
            if self.calls == 2:
                raise JevError("HTTP 503")
            return await super().score_relevance(client, query, passage)

    costs = []
    compressor = JevContextCompressor([_page("a", _long("answer"))], client=FailingClient({}))
    with pytest.raises(JevError):
        _run(compressor.async_get_context("q", cost_callback=costs.append))
    assert costs == [pytest.approx(200 / 1e6 * jev_filter.JEV_INPUT_PRICE_PER_MTOK)]


def test_reused_client_is_not_charged_twice():
    client = FakeClient({"answer": 3.0})
    costs = []
    for _ in range(2):
        _run(JevContextCompressor([_page("a", _long("answer"))], client=client)
             .async_get_context("q", cost_callback=costs.append))
    assert sum(costs) == pytest.approx(client.cost)
