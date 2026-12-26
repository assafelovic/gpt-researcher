"""Deep research terminates when a level yields no results (#1579)."""

import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import pytest

from gpt_researcher.skills.deep_research import DeepResearchSkill


@pytest.mark.asyncio
async def test_stops_when_all_query_processors_return_none():
    researcher = SimpleNamespace(
        cfg=SimpleNamespace(
            deep_research_breadth=2,
            deep_research_depth=3,
            deep_research_concurrency=2,
            strategic_llm_provider="openai",
            strategic_llm_model="gpt",
            reasoning_effort=None,
            config_path=None,
        ),
        websocket=None,
        tone=None,
        headers={},
        visited_urls=set(), query_domains=[],
        mcp_configs=None,
        mcp_strategy=None,
        report_source="web", document_urls=None, documents=None, vector_store=None, vector_store_filter=None,
    )
    skill = DeepResearchSkill(researcher)

    async def fake_generate(query, num_queries=3):
        return [
            {"query": "q1", "researchGoal": "g1"},
            {"query": "q2", "researchGoal": "g2"},
        ]

    # Force every process_query path to fail by making nested research raise
    async def boom(*a, **k):
        raise RuntimeError("retriever misconfigured")

    skill.generate_search_queries = fake_generate  # type: ignore

    with patch("gpt_researcher.GPTResearcher") as MockR:
        inst = MockR.return_value
        inst.conduct_research = AsyncMock(side_effect=boom)
        inst.visited_urls = set()
        inst.research_sources = []
        out = await skill.deep_research(query="topic", breadth=2, depth=3)

    assert out["learnings"] == []
    assert out["context"] == []
    # No recursion into deeper layers with empty goals
    assert MockR.call_count == 2  # one per top-level query only


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("empty_context", "useful_context", "context_text"),
    [([], "evidence", "evidence"), ("  \n ", ["first", "second"], "first\nsecond")],
)
async def test_only_branches_with_evidence_extract_findings_and_descend(
    empty_context, useful_context, context_text,
):
    costs = []
    researcher = SimpleNamespace(
        cfg=SimpleNamespace(config_path=None), websocket=None, tone=None,
        query_domains=[],
        headers={}, visited_urls=set(), mcp_configs=None, mcp_strategy=None,
        report_source="web", document_urls=None, documents=None, vector_store=None, vector_store_filter=None,
        add_costs=costs.append,
    )
    skill = DeepResearchSkill(researcher)
    root_queries = [
        {"query": "empty", "researchGoal": "empty branch"},
        {"query": "useful", "researchGoal": "useful branch"},
    ]
    skill.generate_search_queries = AsyncMock(
        side_effect=lambda query, num_queries: root_queries if query == "topic" else []
    )
    skill.process_research_results = AsyncMock(return_value={
        "learnings": ["a finding"], "citations": {}, "followUpQuestions": ["why?"],
    })

    def child(query, **kwargs):
        return SimpleNamespace(
            conduct_research=AsyncMock(return_value=empty_context if query == "empty" else useful_context),
            visited_urls={f"https://example.org/{query}"},
            research_sources=[{"url": f"https://example.org/{query}"}],
            get_costs=lambda: 0.25,
        )

    progress = []
    with patch("gpt_researcher.GPTResearcher", side_effect=child):
        result = await skill.deep_research(
            "topic", breadth=2, depth=2,
            on_progress=lambda update: progress.append((update.total_queries, update.completed_queries)),
        )

    skill.process_research_results.assert_awaited_once_with(query="useful", context=useful_context)
    plans = [call.args[0] for call in skill.generate_search_queries.await_args_list]
    assert len(plans) == 2
    assert "useful branch" in plans[1]
    assert result["learnings"] == ["a finding"]
    assert result["context"] == [context_text]
    assert set(result["visited_urls"]) == {
        "https://example.org/empty", "https://example.org/useful",
    }
    assert {source["url"] for source in result["sources"]} == set(result["visited_urls"])
    assert costs == [0.25, 0.25]
    assert (2, 2) in progress
