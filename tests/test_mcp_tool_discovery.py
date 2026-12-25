"""Offline regression tests for discovery across multiple MCP servers."""
import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from gpt_researcher.mcp.client import MCPClientManager
from gpt_researcher.retrievers.mcp.retriever import MCPRetriever


def test_null_name_does_not_select_all_servers():
    manager = MCPClientManager([{"name": None}, {"name": "papers"}])
    assert list(manager.convert_configs_to_langchain_format()) == ["mcp_server_1", "papers"]


@pytest.mark.asyncio
async def test_partial_discovery_is_retried_until_complete(caplog):
    researcher = SimpleNamespace(mcp_configs=[{"name": "books"}, {"name": "papers"}], cfg=None)
    retriever = MCPRetriever("query", researcher=researcher)
    results = {"books": ["lookup"], "papers": ConnectionError("private endpoint")}

    async def get_tools(*, server_name=None):
        tools = []
        names = results if server_name is None else [server_name]
        for name in names:
            result = results[name]
            if isinstance(result, Exception):
                raise result
            tools.extend(result)
        return tools

    client = SimpleNamespace(connections=results, get_tools=AsyncMock(side_effect=get_tools))
    retriever.client_manager._client = client

    assert await retriever._get_all_tools() == ["lookup"]
    assert "papers" in caplog.text
    assert "private endpoint" not in caplog.text

    results["papers"] = ["search"]
    assert await retriever._get_all_tools() == ["lookup", "search"]
    assert await retriever._get_all_tools() == ["lookup", "search"]
    assert client.get_tools.await_count == 4


@pytest.mark.asyncio
async def test_discovery_preserves_config_order_across_failures():
    last_started = asyncio.Event()

    async def get_tools(*, server_name=None):
        if server_name == "first":
            await last_started.wait()
            return ["a", "b"]
        if server_name in (None, "broken"):
            raise TimeoutError()
        last_started.set()
        return ["c"]

    manager = MCPClientManager([])
    manager._client = SimpleNamespace(
        connections={"first": {}, "broken": {}, "last": {}}, get_tools=get_tools
    )
    assert await asyncio.wait_for(manager.get_all_tools(), 2) == ["a", "b", "c"]


@pytest.mark.asyncio
async def test_all_servers_failed():
    manager = MCPClientManager([])
    manager._client = SimpleNamespace(
        connections={"a": {}, "b": {}}, get_tools=AsyncMock(side_effect=ConnectionError)
    )
    assert await manager.get_all_tools() == []


@pytest.mark.asyncio
async def test_discovery_propagates_cancellation():
    manager = MCPClientManager([])
    manager._client = SimpleNamespace(
        connections={"a": {}}, get_tools=AsyncMock(side_effect=asyncio.CancelledError)
    )
    with pytest.raises(asyncio.CancelledError):
        await manager.get_all_tools()
