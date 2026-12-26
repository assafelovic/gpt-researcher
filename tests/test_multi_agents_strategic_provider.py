"""Check the provider and model passed to each LangGraph completion."""
import json
from unittest.mock import mock_open, patch

import pytest


@pytest.mark.parametrize(
    ("strategic", "task_provider", "expected"),
    [
        ("ollama:gemma3:27b", None, ("ollama", "gemma3:27b")),
        ("deepseek:deepseek-chat", "ollama", ("deepseek", "deepseek-chat")),
        (None, "ollama", ("ollama", "task-model")),
        (None, None, ("openai", "task-model")),
    ],
)
@pytest.mark.asyncio
async def test_multi_agent_provider_selection(monkeypatch, strategic, task_provider, expected):
    # The CLI entry point checks tracing settings at import time.
    monkeypatch.setenv("MONOCLE_TRACING", "false")
    monkeypatch.setenv("LANGCHAIN_API_KEY", "")
    from multi_agents import agents
    from multi_agents.agents.utils import llms
    from multi_agents.main import open_task

    monkeypatch.setenv("SMART_LLM", "openai:gpt-4o-mini")
    monkeypatch.delenv("LLM_PROVIDER", raising=False)
    if strategic is None:
        monkeypatch.delenv("STRATEGIC_LLM", raising=False)
    else:
        monkeypatch.setenv("STRATEGIC_LLM", strategic)

    settings = {"model": "task-model"}
    if task_provider:
        settings["llm_provider"] = task_provider
    with patch("multi_agents.main.open", mock_open(read_data=json.dumps(settings))):
        task = open_task()

    calls = []

    async def record_completion(**kwargs):
        calls.append((kwargs["llm_provider"], kwargs["model"]))
        return '{"title":"T","sections":["S"]}'

    monkeypatch.setattr(llms, "create_chat_completion", record_completion)
    state = {"task": task, "initial_research": "seed", "research_data": [], "title": "T"}
    await agents.EditorAgent().plan_research(state)
    await agents.ReviewerAgent().review_draft(state)
    await agents.ReviserAgent().revise_draft(state)
    await agents.WriterAgent().write_sections(state)
    await agents.WriterAgent().revise_headers(task, {})
    await agents.FactCheckerAgent().check_facts(state)
    await agents.VisualizerAgent().generate_visualizations(state)

    assert calls == [expected] * 7
