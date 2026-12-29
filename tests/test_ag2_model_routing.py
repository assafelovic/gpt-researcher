"""Exercise the AG2 workflow offline, up to the provider boundary."""
import sys
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from gpt_researcher.utils import llm
from multi_agents.agents import PublisherAgent, ResearchAgent


@pytest.fixture
def ag2(monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)
    for key in ("STRATEGIC_LLM", "LLM_PROVIDER", "LLM_KWARGS", "OPENAI_BASE_URL"):
        monkeypatch.delenv(key, raising=False)
    monkeypatch.setenv("SMART_LLM", "openai:smart-model")
    monkeypatch.setenv("SMART_TOKEN_LIMIT", "15000")
    monkeypatch.setenv("REASONING_EFFORT", "low")
    monkeypatch.setattr(ResearchAgent, "research", AsyncMock(return_value="findings"))
    monkeypatch.setattr(PublisherAgent, "run", AsyncMock(return_value={}))

    # AG2 is optional. Stub only its message transport, not the workflow agents.
    transport = MagicMock()
    with patch.dict(sys.modules, {"autogen": transport}), patch("dotenv.load_dotenv"):
        from multi_agents.ag2 import main

        yield main, transport


@pytest.mark.asyncio
async def test_ag2_limits_research_to_the_first_distinct_planned_topics(ag2):
    main, _ = ag2
    task = {**main.open_task(), "max_sections": 2}
    provider = MagicMock()
    provider.get_chat_response = AsyncMock(side_effect=[
        '{"title": "Plan", "sections": ["A", "A", "B", "C"]}',
        '{"introduction": "Intro", "conclusion": "End"}',
    ])
    with patch.object(llm, "get_llm", return_value=provider):
        result = await main.ChiefEditorAgent(task).run_research_task()

    assert result["sections"] == ["A", "B"]
    queries = [call.kwargs["query"] for call in ResearchAgent.research.await_args_list]
    assert queries == [task["query"], "A", "B"]


@pytest.mark.asyncio
@pytest.mark.parametrize("missing_model", [False, True])
async def test_ag2_default_and_fallback_reach_editor_and_writer(ag2, monkeypatch, missing_model):
    main, transport = ag2
    task = main.open_task()
    assert task["model"] == "gpt-5.4"
    if missing_model:
        task.pop("model")
        monkeypatch.setenv("SMART_LLM", "ollama:other")

    provider = MagicMock()
    provider.get_chat_response = AsyncMock(side_effect=[
        '{"title": "Plan", "date": "Today", "sections": ["Topic"]}',
        '{"introduction": "Intro", "conclusion": "End"}',
    ])
    with patch.object(llm, "get_llm", return_value=provider) as get_llm:
        result = await main.ChiefEditorAgent(task).run_research_task()

    assert result["title"] == "Plan"
    assert result["introduction"] == "Intro"
    assert get_llm.call_count == 2
    for call in get_llm.call_args_list:
        assert call.args == ("openai",)
        assert call.kwargs == {
            "model": "gpt-5.4", "temperature": None, "max_tokens": 15000,
            "reasoning_effort": "low",
        }
    for factory in (transport.ConversableAgent, transport.GroupChatManager):
        assert factory.called
        assert all(call.kwargs["llm_config"] is False for call in factory.call_args_list)


@pytest.mark.asyncio
@pytest.mark.parametrize("override", [True, False], ids=["strategic-override", "task-with-smart-provider"])
async def test_ag2_provider_and_tag_reach_all_guideline_calls(ag2, monkeypatch, override):
    main, _ = ag2
    if override:
        monkeypatch.setenv("STRATEGIC_LLM", "ollama:llama3:8b")
    else:
        monkeypatch.setenv("SMART_LLM", "ollama:other")
    task = main.open_task()
    if not override:
        task["model"] = "llama3:8b"
    task.update(follow_guidelines=True, max_revisions=1)
    provider = MagicMock()
    provider.get_chat_response = AsyncMock(side_effect=[
        '{"title": "Plan", "date": "Today", "sections": ["Topic"]}',
        "Add detail",
        '{"draft": {"Topic": "Revised"}, "revision_notes": "Done"}',
        '{"introduction": "Intro", "conclusion": "End"}',
        '{"title": "Revised title"}',
    ])
    with patch.object(llm, "get_llm", return_value=provider) as get_llm:
        result = await main.ChiefEditorAgent(task).run_research_task()

    assert result["research_data"] == [{"Topic": "Revised"}]
    assert result["headers"]["title"] == "Revised title"
    assert get_llm.call_count == 5
    for call in get_llm.call_args_list:
        assert call.args == ("ollama",)
        assert call.kwargs == {"model": "llama3:8b", "temperature": 0, "max_tokens": 15000}


@pytest.mark.asyncio
async def test_ag2_editor_explains_failed_plan(ag2):
    main, _ = ag2
    with patch.object(llm, "get_llm", side_effect=ValueError("provider unavailable")):
        with pytest.raises(RuntimeError, match="editor model returned no research plan"):
            await main.ChiefEditorAgent(main.open_task()).run_research_task()
