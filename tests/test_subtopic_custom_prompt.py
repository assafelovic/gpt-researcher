"""Subtopic reports must not silently drop ``custom_prompt`` (#2496).

``generate_report`` checked ``report_type == "subtopic_report"`` before
``custom_prompt``, so a custom instruction never reached the model for
subtopic reports while working for research reports.
"""
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import pytest

from gpt_researcher.actions import report_generation
from gpt_researcher.utils.enum import Tone

INSTRUCTION = "Express distances in nautical miles and label them NM."


def _cfg():
    return SimpleNamespace(
        report_format="APA",
        total_words=1200,
        language="english",
        smart_llm_model="gpt-4.1",
        smart_llm_provider="openai",
        smart_token_limit=4000,
        llm_kwargs=None,
    )


async def _content(report_type, custom_prompt):
    completion = AsyncMock(return_value="Report body")
    with patch.object(report_generation, "create_chat_completion", completion):
        result = await report_generation.generate_report(
            query="Distance",
            context="The route is 8 km long.",
            agent_role_prompt="Researcher",
            report_type=report_type,
            tone=Tone.Objective,
            report_source="web",
            websocket=None,
            cfg=_cfg(),
            main_topic="Transport",
            custom_prompt=custom_prompt,
        )
    assert result == "Report body"
    return completion.await_args.kwargs["messages"][1]["content"]


@pytest.mark.asyncio
async def test_subtopic_report_includes_custom_prompt():
    content = await _content("subtopic_report", INSTRUCTION)
    assert INSTRUCTION in content
    # The subtopic prompt (and its research context) is preserved, not replaced.
    assert "8 km" in content


@pytest.mark.asyncio
async def test_subtopic_report_without_custom_prompt_unchanged():
    content = await _content("subtopic_report", "")
    assert INSTRUCTION not in content
    assert "8 km" in content


@pytest.mark.asyncio
async def test_research_report_still_includes_custom_prompt():
    content = await _content("research_report", INSTRUCTION)
    assert INSTRUCTION in content
