"""Regression tests for MCPResearchSkill tool-bound LLM cost tracking (#2548)."""

from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from langchain_core.messages import AIMessage

from gpt_researcher.llm_provider.generic.base import GenericLLMProvider
from gpt_researcher.mcp.research import MCPResearchSkill


class _CostTrackingResearcher:
    def __init__(self, *, step: str = "research", falsy: bool = False):
        self.research_costs = 0.0
        self.step_costs: dict[str, float] = {}
        self._current_step = step
        self._falsy = falsy

    def __bool__(self) -> bool:
        return not self._falsy

    def add_costs(self, cost: float) -> None:
        self.research_costs += cost
        self.step_costs[self._current_step] = (
            self.step_costs.get(self._current_step, 0.0) + cost
        )

    def get_costs(self) -> float:
        return self.research_costs

    def get_step_costs(self) -> dict[str, float]:
        return dict(self.step_costs)


def _make_cfg(provider: str = "openai", model: str = "gpt-4o-mini"):
    return SimpleNamespace(
        strategic_llm_provider=provider,
        strategic_llm_model=model,
        llm_kwargs={},
    )


def _make_tool(name: str = "lookup", result: object = None, exc: Exception | None = None):
    tool = MagicMock()
    tool.name = name
    tool.description = "Lookup mock data"
    if exc is not None:
        tool.ainvoke = AsyncMock(side_effect=exc)
    else:
        tool.ainvoke = AsyncMock(
            return_value=result if result is not None else [{"title": "Doc", "body": "Body"}]
        )
    return tool


def _mock_provider(response: AIMessage):
    bound = MagicMock()
    bound.ainvoke = AsyncMock(return_value=response)
    llm = MagicMock()
    llm.bind_tools = MagicMock(return_value=bound)
    return GenericLLMProvider(llm)


@pytest.mark.asyncio
async def test_conduct_research_with_tools_records_usage_cost_on_tool_call():
    researcher = _CostTrackingResearcher(step="research")
    skill = MCPResearchSkill(_make_cfg(), researcher=researcher)
    tool = _make_tool("lookup")
    response = AIMessage(
        content="",
        tool_calls=[{"name": "lookup", "args": {"q": "alpha"}, "id": "call_1"}],
        usage_metadata={"input_tokens": 1000, "output_tokens": 200, "total_tokens": 1200},
    )

    with patch(
        "gpt_researcher.llm_provider.generic.base.GenericLLMProvider.from_provider",
        return_value=_mock_provider(response),
    ):
        results = await skill.conduct_research_with_tools("alpha query", [tool])

    # gpt-4o-mini: $0.15/MTok input + $0.60/MTok output -> (150 + 120) / 1_000_000 = 0.00027
    expected = (1000 * 0.15 + 200 * 0.6) / 1_000_000
    assert len(results) == 1
    assert researcher.get_costs() == pytest.approx(expected)
    assert researcher.get_step_costs()["research"] == pytest.approx(expected)


@pytest.mark.asyncio
async def test_conduct_research_with_tools_records_cost_for_text_only_response():
    researcher = _CostTrackingResearcher(step="research")
    skill = MCPResearchSkill(_make_cfg(), researcher=researcher)
    tool = _make_tool("lookup")
    response = AIMessage(
        content="Direct analysis without invoking any tool.",
        usage_metadata={"input_tokens": 500, "output_tokens": 100, "total_tokens": 600},
    )

    with patch(
        "gpt_researcher.llm_provider.generic.base.GenericLLMProvider.from_provider",
        return_value=_mock_provider(response),
    ):
        results = await skill.conduct_research_with_tools("beta query", [tool])

    expected = (500 * 0.15 + 100 * 0.6) / 1_000_000
    assert any(r["href"] == "mcp://llm_analysis" for r in results)
    assert researcher.get_costs() == pytest.approx(expected)
    assert researcher.get_step_costs()["research"] == pytest.approx(expected)


@pytest.mark.asyncio
async def test_conduct_research_with_tools_records_cost_even_when_tool_fails():
    researcher = _CostTrackingResearcher(step="research")
    skill = MCPResearchSkill(_make_cfg(), researcher=researcher)
    tool = _make_tool("lookup", exc=RuntimeError("tool failed"))
    response = AIMessage(
        content="",
        tool_calls=[{"name": "lookup", "args": {"q": "err"}, "id": "call_err"}],
        usage_metadata={"input_tokens": 800, "output_tokens": 100, "total_tokens": 900},
    )

    with patch(
        "gpt_researcher.llm_provider.generic.base.GenericLLMProvider.from_provider",
        return_value=_mock_provider(response),
    ):
        results = await skill.conduct_research_with_tools("err query", [tool])

    expected = (800 * 0.15 + 100 * 0.6) / 1_000_000
    assert results == []
    assert researcher.get_costs() == pytest.approx(expected)
    assert researcher.get_step_costs()["research"] == pytest.approx(expected)


@pytest.mark.asyncio
async def test_conduct_research_with_tools_estimates_cost_without_usage_metadata():
    researcher = _CostTrackingResearcher(step="research")
    skill = MCPResearchSkill(_make_cfg(), researcher=researcher)
    tool = _make_tool("lookup")
    response = AIMessage(
        content="",
        tool_calls=[{"name": "lookup", "args": {"q": "fallback"}, "id": "call_fb"}],
    )

    with patch(
        "gpt_researcher.llm_provider.generic.base.GenericLLMProvider.from_provider",
        return_value=_mock_provider(response),
    ):
        await skill.conduct_research_with_tools("fallback query", [tool])

    assert researcher.get_costs() > 0.0
    assert researcher.get_step_costs()["research"] == pytest.approx(researcher.get_costs())


@pytest.mark.asyncio
async def test_conduct_research_with_tools_handles_none_and_falsy_researcher():
    tool = _make_tool("lookup")
    response = AIMessage(
        content="Analysis",
        usage_metadata={"input_tokens": 200, "output_tokens": 50, "total_tokens": 250},
    )

    skill_none = MCPResearchSkill(_make_cfg(), researcher=None)
    with patch(
        "gpt_researcher.llm_provider.generic.base.GenericLLMProvider.from_provider",
        return_value=_mock_provider(response),
    ):
        results = await skill_none.conduct_research_with_tools("none query", [tool])
    assert len(results) == 1

    falsy_researcher = _CostTrackingResearcher(step="research", falsy=True)
    skill_falsy = MCPResearchSkill(_make_cfg(), researcher=falsy_researcher)
    with patch(
        "gpt_researcher.llm_provider.generic.base.GenericLLMProvider.from_provider",
        return_value=_mock_provider(response),
    ):
        await skill_falsy.conduct_research_with_tools("falsy query", [tool])

    expected = (200 * 0.15 + 50 * 0.6) / 1_000_000
    assert falsy_researcher.get_costs() == pytest.approx(expected)
