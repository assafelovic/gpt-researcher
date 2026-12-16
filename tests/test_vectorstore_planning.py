"""Vector-store research can plan and retrieve without a web-search provider."""

import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock, call

import pytest

from gpt_researcher.skills import researcher as researcher_module
from gpt_researcher.skills.researcher import ResearchConductor


@pytest.mark.asyncio
async def test_vectorstore_research_does_not_require_web_search(monkeypatch):
    web_queries = []

    class UnconfiguredWebRetriever:
        def __init__(self, query, query_domains=None):
            web_queries.append(query)
            raise ValueError("Web search API key is not configured")

    vector_filter = {"collection": "internal"}
    retrieve = AsyncMock(side_effect=lambda query, _filter: f"Stored evidence for {query}")
    researcher = SimpleNamespace(
        query="original question",
        verbose=False,
        websocket=None,
        agent="agent",
        role="research role",
        source_urls=None,
        report_source="langchain_vectorstore",
        report_type="research_report",
        cfg=SimpleNamespace(curate_sources=False, max_search_results_per_query=5),
        retrievers=[UnconfiguredWebRetriever],
        vector_store_filter=vector_filter,
        parent_query="",
        kwargs={},
        add_costs=lambda *_: None,
        context_manager=SimpleNamespace(
            get_similar_content_by_query_with_vectorstore=retrieve,
        ),
    )
    plan = AsyncMock(return_value=["targeted query"])
    monkeypatch.setattr(researcher_module, "plan_research_outline", plan)
    monkeypatch.setattr(researcher_module, "stream_output", AsyncMock())

    context = await ResearchConductor(researcher).conduct_research()

    assert web_queries == []
    assert plan.await_args.kwargs["search_results"] == []
    assert retrieve.await_args_list == [
        call("targeted query", vector_filter),
        call("original question", vector_filter),
    ]
    assert context == [
        "Stored evidence for targeted query",
        "Stored evidence for original question",
    ]


def _vector_search(retrieve):
    researcher = SimpleNamespace(
        verbose=False,
        report_type="research_report",
        context_manager=SimpleNamespace(get_similar_content_by_query_with_vectorstore=retrieve),
    )
    conductor = ResearchConductor(researcher)
    conductor.plan_research = AsyncMock(return_value=["planned"])
    return conductor._get_context_by_vectorstore("original")


@pytest.mark.asyncio
@pytest.mark.parametrize("error", [ValueError("search failed"), asyncio.CancelledError()])
async def test_vectorstore_failure_drains_sibling_before_returning(error):
    started = asyncio.Event()
    release = asyncio.Event()
    stopped = asyncio.Event()

    async def retrieve(query, _filter):
        if query == "planned":
            await started.wait()
            raise error
        started.set()
        try:
            await release.wait()
        finally:
            await asyncio.sleep(0)
            stopped.set()

    try:
        with pytest.raises(type(error)):
            await asyncio.wait_for(_vector_search(retrieve), timeout=5)
        assert stopped.is_set()
    finally:
        release.set()
        await asyncio.wait_for(stopped.wait(), timeout=5)


@pytest.mark.asyncio
async def test_cancelling_vectorstore_search_allows_sibling_cleanup():
    started = asyncio.Event()
    cleanup_started = asyncio.Event()
    finish_cleanup = asyncio.Event()
    stopped = asyncio.Event()

    async def retrieve(query, _filter):
        if query == "original":
            started.set()
        try:
            await asyncio.Event().wait()
        finally:
            if query == "original":
                cleanup_started.set()
                await finish_cleanup.wait()
                stopped.set()

    search = asyncio.create_task(_vector_search(retrieve))
    await asyncio.wait_for(started.wait(), timeout=5)
    search.cancel()
    await asyncio.wait_for(cleanup_started.wait(), timeout=5)
    # Let the other query exit while this one is still cleaning up.
    await asyncio.sleep(0)
    finish_cleanup.set()
    with pytest.raises(asyncio.CancelledError):
        await asyncio.wait_for(search, timeout=5)
    assert stopped.is_set()
