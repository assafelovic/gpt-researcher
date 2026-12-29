"""Regression tests: the original query must not be researched twice."""

import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock

from gpt_researcher.skills.researcher import ResearchConductor


def _make_conductor(report_type, planned):
    researcher = SimpleNamespace(
        verbose=False,
        websocket=None,
        report_type=report_type,
        retrievers=[],
        cfg=SimpleNamespace(mcp_strategy="fast"),
    )
    conductor = ResearchConductor(researcher)
    conductor.plan_research = AsyncMock(return_value=list(planned))
    conductor._get_initial_search_results = AsyncMock(return_value=[])
    processed = []

    async def fake_process(sub_query):
        processed.append(sub_query)
        return f"context:{sub_query}"

    conductor._process_sub_query = fake_process
    conductor._process_sub_query_with_vectorstore = fake_process
    return conductor, processed


def test_web_search_does_not_repeat_planned_original_query():
    conductor, processed = _make_conductor(
        "research_report", ["original query", "sub query"]
    )
    context = asyncio.run(conductor._get_context_by_web_search("original query"))
    assert processed == ["original query", "sub query"]
    assert context.count("context:original query") == 1


def test_web_search_still_appends_unplanned_original_query():
    conductor, processed = _make_conductor("research_report", ["sub query"])
    asyncio.run(conductor._get_context_by_web_search("original query"))
    assert processed == ["sub query", "original query"]


def test_vectorstore_does_not_repeat_planned_original_query():
    conductor, processed = _make_conductor(
        "research_report", [" original query ", "sub query"]
    )
    asyncio.run(
        conductor._get_context_by_vectorstore("original query", object())
    )
    assert processed == [" original query ", "sub query"]


def test_subtopic_report_does_not_append_original_query():
    conductor, processed = _make_conductor("subtopic_report", ["sub query"])
    asyncio.run(conductor._get_context_by_web_search("original query"))
    assert processed == ["sub query"]
