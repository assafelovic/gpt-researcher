"""An explicit empty MCP tool selection must not trigger keyword fallback.

When the selection model returns a successfully parsed
``{"selected_tools": []}`` it has judged every available tool irrelevant.
Overriding that with pattern matching binds unrelated tools (anything whose
name contains e.g. ``get``) to the research model, so they can be executed
and their results stored as research context. Fallback must remain for
malformed/missing responses and selections with no usable entries.
"""

import json
from types import SimpleNamespace

import pytest

from gpt_researcher.mcp.tool_selector import MCPToolSelector


class FakeTool:
    def __init__(self, name):
        self.name = name
        self.description = f"{name} description"


# Both names score in the keyword fallback ("get"), as in the report.
TOOLS = [FakeTool("get_weather"), FakeTool("get_exchange_rate")]


def make_selector(response):
    selector = MCPToolSelector(SimpleNamespace())

    async def fake_llm(prompt):
        return response

    selector._call_llm_for_tool_selection = fake_llm
    return selector


@pytest.mark.asyncio
async def test_explicit_empty_selection_is_preserved():
    selector = make_selector(json.dumps({
        "selected_tools": [],
        "selection_reasoning": "Neither tool is relevant",
    }))

    picked = await selector.select_relevant_tools("papers", TOOLS, max_tools=2)

    assert picked == []


@pytest.mark.asyncio
async def test_malformed_response_still_falls_back():
    selector = make_selector("unparseable")

    picked = await selector.select_relevant_tools("papers", TOOLS, max_tools=2)

    assert [tool.name for tool in picked] == ["get_weather", "get_exchange_rate"]


@pytest.mark.asyncio
async def test_missing_selected_tools_still_falls_back():
    selector = make_selector(json.dumps({"selection_reasoning": "no list"}))

    picked = await selector.select_relevant_tools("papers", TOOLS, max_tools=2)

    assert [tool.name for tool in picked] == ["get_weather", "get_exchange_rate"]


@pytest.mark.asyncio
async def test_unusable_selection_still_falls_back():
    selector = make_selector(json.dumps({
        "selected_tools": [{"index": 99}],
        "selection_reasoning": "out of range",
    }))

    picked = await selector.select_relevant_tools("papers", TOOLS, max_tools=2)

    assert [tool.name for tool in picked] == ["get_weather", "get_exchange_rate"]
