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
