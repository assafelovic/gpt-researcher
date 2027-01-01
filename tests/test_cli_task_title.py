"""The CLI title call must leave room for reasoning models."""

from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

import cli


@pytest.mark.asyncio
async def test_task_title_leaves_room_for_reasoning(monkeypatch):
    mock = AsyncMock(return_value='"Short Title"')
    monkeypatch.setattr(cli, "create_chat_completion", mock)
    researcher = SimpleNamespace(
        cfg=SimpleNamespace(
            fast_llm_model="gpt-5.4-mini", fast_llm_provider="openai", llm_kwargs={}
        ),
        add_costs=lambda cost: None,
    )

    title = await cli._generate_task_title("query", "# Report", researcher)

    assert title == "Short Title"
    kwargs = mock.await_args.kwargs
    assert kwargs["max_tokens"] >= 2000
    assert kwargs["reasoning_effort"] == "low"
