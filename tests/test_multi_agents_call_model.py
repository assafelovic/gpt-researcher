import sys
from importlib import import_module
from unittest.mock import MagicMock, patch

import pytest


@pytest.mark.asyncio
async def test_call_model_gives_reasoning_models_the_smart_token_budget(monkeypatch):
    from gpt_researcher.config.config import Config
    from multi_agents.agents.utils import llms

    seen = {}

    async def fake_completion(**kwargs):
        seen.update(kwargs)
        return '{"introduction": "Intro", "conclusion": "End"}'

    monkeypatch.setattr(llms, "create_chat_completion", fake_completion)
    result = await llms.call_model([{"role": "user", "content": "Write it"}], "gpt-5.4", response_format="json")

    cfg = Config()
    assert seen["max_tokens"] == cfg.smart_token_limit
    assert seen["reasoning_effort"] == cfg.reasoning_effort
    assert result == {"introduction": "Intro", "conclusion": "End"}


@pytest.mark.asyncio
async def test_writer_explains_an_empty_model_answer(monkeypatch):
    from multi_agents.agents import writer as writer_module

    async def nothing(*args, **kwargs):
        return None

    monkeypatch.setattr(writer_module, "call_model", nothing)
    agent = writer_module.WriterAgent()
    state = {"title": "Heat", "research_data": [], "task": {"model": "gpt-5.4", "verbose": False}}
    with pytest.raises(RuntimeError, match="returned no introduction and conclusion"):
        await agent.run(state)


@pytest.mark.asyncio
async def test_writer_keeps_the_original_request_and_limits_references(monkeypatch):
    from multi_agents.agents import writer

    seen = {}

    async def write(prompt, *args, **kwargs):
        seen["request"] = prompt[1]["content"]
        return {"introduction": "No sources were retrieved.", "sources": []}

    monkeypatch.setattr(writer, "call_model", write)
    result = await writer.WriterAgent().run(
        {
            "title": "Battery materials",
            "research_data": [],
            "task": {
                "query": "Write NODATA if no papers were actually retrieved.",
                "model": "gpt-4o",
            },
        }
    )

    assert "Original request: Write NODATA if no papers were actually retrieved." in seen["request"]
    assert "use only source links present in the research data" in seen["request"]
    assert "leave the sources list empty" in seen["request"]
    assert result["sources"] == []


@pytest.mark.asyncio
async def test_fact_checker_receives_the_published_references(monkeypatch):
    from multi_agents.agents import fact_checker

    async def review(prompt, *args, **kwargs):
        request = prompt[1]["content"]
        assert "Only cite papers retrieved during this run." in request
        assert "References:\n['[Example paper](https://example.org/paper)']" in request
        return "Remove the reference because the research data provides no source for it."

    monkeypatch.setattr(fact_checker, "call_model", review)
    result = await fact_checker.FactCheckerAgent().run(
        {
            "task": {
                "query": "Only cite papers retrieved during this run.",
                "model": "gpt-4o",
            },
            "research_data": [],
            "sources": ["[Example paper](https://example.org/paper)"],
        }
    )

    assert result["fact_check_notes"].startswith("Remove the reference")
    assert result["fact_check_revision_count"] == 1


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "module_name", ["multi_agents.agents.editor", "multi_agents.ag2.agents.editor"]
)
async def test_planner_retains_sections_missing_from_initial_research(monkeypatch, module_name):
    with patch.dict(sys.modules, {"autogen": MagicMock()}):
        editor = import_module(module_name)
    question = "Compare experimental and observational evidence separately."
    initial_research = "The first search returned experimental evidence."

    async def plan(prompt, **kwargs):
        request = prompt[1]["content"]
        assert f"Original request: {question}" in request
        assert initial_research in request
        assert "Keep explicitly requested topics in the outline" in request
        assert "a maximum of 2 section headers" in request
        return {"title": "Evidence", "sections": ["Experimental", "Observational"]}

    monkeypatch.setattr(editor, "call_model", plan)
    result = await editor.EditorAgent().plan_research(
        {
            "initial_research": initial_research,
            "task": {"query": question, "model": "gpt-4o", "max_sections": 2},
        }
    )
    assert result["sections"] == ["Experimental", "Observational"]
