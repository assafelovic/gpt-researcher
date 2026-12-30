"""Deep research reports are written with an agent role, like every other report."""

import json
from unittest.mock import AsyncMock

import pytest

from gpt_researcher import GPTResearcher

ROLE = "You are a marine biologist."


@pytest.fixture
def llm(monkeypatch):
    monkeypatch.setenv("RETRIEVER", "duckduckgo")
    monkeypatch.delenv("AGENT_ROLE", raising=False)
    choose = AsyncMock(return_value=json.dumps({"server": "Marine Agent", "agent_role_prompt": ROLE}))
    write = AsyncMock(return_value="# Report")
    monkeypatch.setattr("gpt_researcher.actions.agent_creator.create_chat_completion", choose)
    monkeypatch.setattr("gpt_researcher.actions.report_generation.create_chat_completion", write)
    return choose, write


def deep_researcher(**kwargs):
    researcher = GPTResearcher(query="Why do corals bleach?", report_type="deep", verbose=False, **kwargs)
    researcher.deep_researcher.run = AsyncMock(return_value="Heat causes bleaching.")
    return researcher


def system_prompt(write):
    return write.await_args.kwargs["messages"][0]["content"]


async def test_deep_research_report_uses_the_selected_role(llm):
    choose, write = llm
    researcher = deep_researcher()

    await researcher.conduct_research()
    await researcher.write_report()

    choose.assert_awaited_once()
    assert (researcher.agent, researcher.role) == ("Marine Agent", ROLE)
    assert system_prompt(write) == ROLE


async def test_deep_research_keeps_a_supplied_role(llm):
    choose, write = llm
    researcher = deep_researcher(agent="My Agent", role="You are my agent.")

    await researcher.conduct_research()
    await researcher.write_report()

    choose.assert_not_awaited()
    assert system_prompt(write) == "You are my agent."


async def test_deep_research_costs_stay_under_their_own_step(llm):
    researcher = deep_researcher()

    async def run(on_progress=None):
        researcher.add_costs(0.5)
        return "Heat causes bleaching."

    researcher.deep_researcher.run = run
    await researcher.conduct_research()

    assert researcher.get_step_costs() == {"deep_research": 0.5}
