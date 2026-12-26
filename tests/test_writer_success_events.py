"""Regression tests for #2486: ReportGenerator must not emit
``introduction_written`` / ``conclusion_written`` success events when
generation failed and returned empty (or whitespace-only) content.

``write_report_introduction()`` / ``write_conclusion()`` catch LLM
completion exceptions, log them, and return ``""``. The writer used to
stream the success event whenever ``verbose`` was on, without checking
the returned content, so WebSocket clients (and the frontend run-state
reducer) marked the writing stage done for a section that was never
written.
"""

from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import pytest

from gpt_researcher.skills.writer import ReportGenerator


def _make_generator():
    researcher = SimpleNamespace(
        query="Example",
        cfg=SimpleNamespace(agent_role="role prompt"),
        role="role",
        report_type="detailed_report",
        report_source="web",
        tone="objective",
        websocket=object(),
        headers={},
        verbose=True,
        context="One fact.",
        kwargs={},
        add_costs=lambda *a, **kw: None,
        prompt_family=object(),
        get_research_images=lambda: [],
    )
    return ReportGenerator(researcher)


def _event_names(stream_mock):
    return [call.args[1] for call in stream_mock.await_args_list]


@pytest.mark.asyncio
@pytest.mark.parametrize("content", ["", "   \n\t"])
async def test_no_introduction_written_event_for_empty_content(content):
    generator = _make_generator()
    with patch(
        "gpt_researcher.skills.writer.write_report_introduction",
        AsyncMock(return_value=content),
    ), patch(
        "gpt_researcher.skills.writer.stream_output", AsyncMock()
    ) as stream:
        result = await generator.write_introduction()

    assert result == content
    assert _event_names(stream) == ["writing_introduction"]


@pytest.mark.asyncio
@pytest.mark.parametrize("content", ["", "   \n\t"])
async def test_no_conclusion_written_event_for_empty_content(content):
    generator = _make_generator()
    with patch(
        "gpt_researcher.skills.writer.write_conclusion",
        AsyncMock(return_value=content),
    ), patch(
        "gpt_researcher.skills.writer.stream_output", AsyncMock()
    ) as stream:
        result = await generator.write_report_conclusion("One fact.")

    assert result == content
    assert _event_names(stream) == ["writing_conclusion"]


@pytest.mark.asyncio
async def test_success_events_still_emitted_for_real_content():
    generator = _make_generator()
    with patch(
        "gpt_researcher.skills.writer.write_report_introduction",
        AsyncMock(return_value="Generated introduction."),
    ), patch(
        "gpt_researcher.skills.writer.write_conclusion",
        AsyncMock(return_value="Generated conclusion."),
    ), patch(
        "gpt_researcher.skills.writer.stream_output", AsyncMock()
    ) as stream:
        await generator.write_introduction()
        await generator.write_report_conclusion("One fact.")

    assert _event_names(stream) == [
        "writing_introduction",
        "introduction_written",
        "writing_conclusion",
        "conclusion_written",
    ]
