"""An unusable langchain-mcp-adapters must not turn an MCP request into a Tavily search."""

import json
import subprocess
import sys
from types import SimpleNamespace

import pytest

from gpt_researcher.mcp import client
from gpt_researcher.retrievers.mcp.retriever import MCPRetriever

BREAK_ADAPTER = {
    "missing": 'sys.modules["langchain_mcp_adapters"] = None',
    "incompatible": """
class IncompatibleAdapter:
    def find_spec(self, name, path=None, target=None):
        if name == "langchain_mcp_adapters":
            raise RuntimeError("incompatible version")

sys.meta_path.insert(0, IncompatibleAdapter())
""",
}

SELECT_RETRIEVERS = """
import json
from types import SimpleNamespace

from gpt_researcher.actions.retriever import get_retrievers

print(json.dumps({
    configured: [
        retriever.__name__
        for retriever in get_retrievers({}, SimpleNamespace(retrievers=configured))
    ]
    for configured in ("mcp", "tavily,mcp")
}))
"""


@pytest.mark.parametrize("problem", BREAK_ADAPTER)
def test_mcp_is_not_replaced_by_tavily(problem):
    # The adapter is looked up once, at import time, so this needs a fresh interpreter. :-)
    result = subprocess.run(
        [sys.executable, "-c", f"import sys\n{BREAK_ADAPTER[problem]}\n{SELECT_RETRIEVERS}"],
        check=False,
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=50,
    )
    assert result.returncode == 0, result.stderr
    assert json.loads(result.stdout.splitlines()[-1]) == {
        "mcp": ["MCPRetriever"],
        "tavily,mcp": ["TavilySearch", "MCPRetriever"],
    }


@pytest.mark.asyncio
async def test_search_without_the_adapter_finds_nothing_and_says_why(monkeypatch, caplog):
    monkeypatch.setattr(client, "HAS_MCP_ADAPTERS", False)
    researcher = SimpleNamespace(mcp_configs=[{"name": "github", "command": "npx"}], cfg=None)

    assert await MCPRetriever("query", researcher=researcher).search_async() == []
    assert "langchain-mcp-adapters not installed" in caplog.text
