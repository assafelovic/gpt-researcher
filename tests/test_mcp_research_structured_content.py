"""Structured LangChain content blocks must not discard MCP tool results.

Anthropic / OpenAI Responses / Gemini adapters can return ``content`` as a
list of blocks (text, tool_use, function_call, ...). Storing that list as the
LLM-analysis body made context aggregation fail on ``content.strip()`` and
drop the successfully retrieved tool evidence; a list of >300 blocks also
broke the analysis-preview concatenation and emptied the whole result.
"""

from types import SimpleNamespace

import pytest

from gpt_researcher.llm_provider.generic.base import GenericLLMProvider
from gpt_researcher.mcp.research import MCPResearchSkill


class FakeTool:
    name = "lookup"
    description = "Find facts"

    async def ainvoke(self, args):
        return "MCP_EVIDENCE_731"


def make_skill(monkeypatch, content):
    response = SimpleNamespace(
        content=content,
        tool_calls=[{"name": "lookup", "args": {"query": "alpha"}}],
    )

    class FakeBoundLLM:
        async def ainvoke(self, messages):
            return response

    llm = SimpleNamespace(bind_tools=lambda tools: FakeBoundLLM())

    monkeypatch.setattr(
        "gpt_researcher.llm_provider.generic.base.GenericLLMProvider.from_provider",
        classmethod(lambda cls, provider, **kwargs: GenericLLMProvider(llm)),
    )
    monkeypatch.setattr(
        "gpt_researcher.prompts.PromptFamily.generate_mcp_research_prompt",
        staticmethod(lambda query, tools: "research prompt"),
    )
    cfg = SimpleNamespace(
        strategic_llm_model="test-model",
        strategic_llm_provider="test",
        llm_kwargs={},
    )
    return MCPResearchSkill(cfg)


async def run(monkeypatch, content):
    skill = make_skill(monkeypatch, content)
    return await skill.conduct_research_with_tools("alpha", [FakeTool()])


def bodies(results):
    return [r["body"] for r in results]


@pytest.mark.asyncio
async def test_tool_only_structured_blocks_keep_tool_evidence(monkeypatch):
    results = await run(
        monkeypatch,
        [{"type": "tool_use", "id": "toolu_1", "name": "lookup", "input": {}}],
    )
    assert any("MCP_EVIDENCE_731" in body for body in bodies(results))
    assert all(isinstance(body, str) for body in bodies(results))
    assert not any("tool_use" in body for body in bodies(results))


@pytest.mark.asyncio
async def test_text_blocks_become_analysis_text(monkeypatch):
    results = await run(
        monkeypatch,
        [
            {"type": "text", "text": "NOTE_0"},
            {"type": "text", "text": "NOTE_1"},
            {"type": "function_call", "name": "lookup", "arguments": "{}"},
        ],
    )
    assert any("MCP_EVIDENCE_731" in body for body in bodies(results))
    analysis = [r for r in results if r["href"] == "mcp://llm_analysis"]
    assert len(analysis) == 1
    assert analysis[0]["body"] == "NOTE_0\nNOTE_1"


@pytest.mark.asyncio
async def test_more_than_300_blocks_keep_tool_evidence(monkeypatch):
    content = [{"type": "text", "text": f"NOTE_{i}"} for i in range(300)]
    content.append({"type": "tool_use", "name": "lookup", "input": {}})
    results = await run(monkeypatch, content)
    assert any("MCP_EVIDENCE_731" in body for body in bodies(results))


@pytest.mark.asyncio
async def test_plain_string_and_string_list_content(monkeypatch):
    results = await run(monkeypatch, "plain analysis")
    assert "plain analysis" in bodies(results)

    results = await run(monkeypatch, ["first", "second"])
    analysis = [r for r in results if r["href"] == "mcp://llm_analysis"]
    assert analysis[0]["body"] == "first\nsecond"
