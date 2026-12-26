"""Calls that could previously wait forever (#1764)."""

import asyncio
from types import SimpleNamespace

import pytest

from gpt_researcher.llm_provider.generic.base import GenericLLMProvider
from gpt_researcher.mcp import client as mcp_client
from gpt_researcher.mcp import research as mcp_research
from gpt_researcher.scraper.web_base_loader import web_base_loader
from gpt_researcher.utils import tools


async def _hang(*args, **kwargs):
    await asyncio.sleep(30)


class SilentModel:
    ainvoke = staticmethod(_hang)

    def bind_tools(self, tools):
        return self


class ToolCallingModel(SilentModel):
    async def ainvoke(self, messages):
        return SimpleNamespace(
            content="", tool_calls=[{"name": "lookup", "args": {}, "id": "1"}]
        )


def _use_model(monkeypatch, model):
    provider = GenericLLMProvider(model, llm_timeout=0.05)
    monkeypatch.setattr(GenericLLMProvider, "from_provider", lambda *a, **k: provider)


def _mcp_skill():
    cfg = SimpleNamespace(
        strategic_llm_model="offline", strategic_llm_provider="openai", llm_kwargs={}
    )
    return mcp_research.MCPResearchSkill(cfg)


SILENT_TOOL = SimpleNamespace(name="lookup", description="", ainvoke=_hang)


@pytest.mark.asyncio
async def test_report_chat_honours_the_llm_timeout(monkeypatch):
    async def answer_without_tools(**kwargs):
        return "fallback"

    _use_model(monkeypatch, SilentModel())
    monkeypatch.setattr(tools, "create_chat_completion", answer_without_tools)
    async with asyncio.timeout(5):
        answer, _ = await tools.create_chat_completion_with_tools(
            messages=[{"role": "user", "content": "hi"}], tools=[SILENT_TOOL],
            model="offline", llm_provider="openai",
        )
    assert answer == "fallback"


@pytest.mark.asyncio
async def test_mcp_research_honours_the_llm_timeout(monkeypatch):
    _use_model(monkeypatch, SilentModel())
    async with asyncio.timeout(5):
        assert await _mcp_skill().conduct_research_with_tools("q", [SILENT_TOOL]) == []


@pytest.mark.asyncio
async def test_silent_mcp_tool_is_abandoned(monkeypatch):
    _use_model(monkeypatch, ToolCallingModel())
    monkeypatch.setattr(mcp_research, "MCP_TIMEOUT_SECONDS", 0.05)
    async with asyncio.timeout(5):
        assert await _mcp_skill().conduct_research_with_tools("q", [SILENT_TOOL]) == []


@pytest.mark.asyncio
async def test_silent_mcp_server_does_not_hide_the_others(monkeypatch):
    async def get_tools(server_name):
        return await _hang() if server_name == "silent" else ["tool"]

    monkeypatch.setattr(mcp_client, "MCP_TIMEOUT_SECONDS", 0.05)
    manager = mcp_client.MCPClientManager([])
    manager._client = SimpleNamespace(
        connections={"silent": {}, "working": {}}, get_tools=get_tools
    )
    async with asyncio.timeout(5):
        assert await manager.discover_tools() == (["tool"], False)


def test_web_page_requests_have_a_timeout():
    timeouts = []

    class Session:
        headers = {}

        def get(self, url, **kwargs):
            timeouts.append(kwargs.get("timeout"))
            return SimpleNamespace(
                text="<p>x</p>", content=b"<p>x</p>", encoding="utf-8",
                apparent_encoding="utf-8", raise_for_status=lambda: None,
            )

    web_base_loader.WebBaseLoaderScraper("https://example.com", Session()).scrape()
    assert timeouts == [web_base_loader.REQUEST_TIMEOUT] * 2
