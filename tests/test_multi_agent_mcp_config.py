"""MCP configs reach the research agents, but not the task: it becomes graph state, which tracing uploads."""

import pytest

from multi_agents.agents import orchestrator

SECRET = "fixture-secret"
CONFIGS = [{"name": "srv", "connection_url": "https://fixture.invalid/mcp", "connection_token": SECRET}]


@pytest.fixture()
def chief(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    task = {"query": "q", "mcp_configs": CONFIGS, "mcp_strategy": "deep"}
    return orchestrator.ChiefEditorAgent(task)


def test_research_agents_receive_the_mcp_config(chief):
    agents = chief._initialize_agents()
    section_researcher = agents["editor"]._initialize_agents()["research"]

    for agent in (agents["research"], section_researcher):
        assert (agent.mcp_configs, agent.mcp_strategy) == (CONFIGS, "deep")


@pytest.mark.asyncio
async def test_graph_state_has_no_mcp_credentials(chief, monkeypatch):
    states = []

    class FakeChain:
        def compile(self):
            return self

        async def ainvoke(self, state, config=None):
            states.append(state)
            return state

    monkeypatch.setattr(chief, "init_research_team", FakeChain)
    await chief.run_research_task()

    assert states[0]["task"]["query"] == "q"
    assert SECRET not in str(states)


@pytest.mark.asyncio
async def test_web_request_options_reach_every_research_agent(tmp_path, monkeypatch):
    from types import SimpleNamespace

    from backend.server.websocket_manager import run_agent
    from multi_agents.agents import researcher

    seen = []

    class FakeResearcher:
        def __init__(self, **kwargs):
            self.cfg = SimpleNamespace(max_search_results_per_query=5)
            seen.append((kwargs, self.cfg))

        async def conduct_research(self):
            return []

        async def write_report(self, existing_headers=None):
            return "report"

    async def research_only(chief):
        agent = chief._initialize_agents()["research"]
        await agent.run_initial_research({"task": chief.task})
        await agent.run_depth_research({"task": chief.task, "topic": "section"})
        return {"report": "report"}

    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(researcher, "GPTResearcher", FakeResearcher)
    monkeypatch.setattr(orchestrator.ChiefEditorAgent, "run_research_task", research_only)

    await run_agent("q", "multi_agents", "hybrid", ["https://fixture.invalid/page"],
                    ["https://fixture.invalid/a.pdf"], None, None, stream_output=None,
                    query_domains=["fixture.invalid"], max_search_results=2, logs_handler=object())

    assert len(seen) == 2
    for kwargs, cfg in seen:
        assert kwargs["report_source"] == "hybrid"
        assert kwargs["source_urls"] == ["https://fixture.invalid/page"]
        assert kwargs["document_urls"] == ["https://fixture.invalid/a.pdf"]
        assert kwargs["query_domains"] == ["fixture.invalid"]
        assert cfg.max_search_results_per_query == 2
