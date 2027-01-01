"""write_report() must pass the researcher's prompt_family to generate_report()."""

from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import pytest

from gpt_researcher.skills.writer import ReportGenerator


def _make_generator(**extra):
    researcher = SimpleNamespace(
        query="Example",
        cfg=SimpleNamespace(agent_role="role prompt"),
        role="role",
        report_type="research_report",
        report_source="web",
        tone="objective",
        websocket=None,
        headers={},
        verbose=False,
        context="One fact.",
        kwargs={},
        add_costs=lambda *a, **kw: None,
        get_research_images=lambda: [],
        **extra,
    )
    return ReportGenerator(researcher)


@pytest.mark.asyncio
async def test_write_report_passes_prompt_family():
    family = object()
    generator = _make_generator(prompt_family=family)
    with patch(
        "gpt_researcher.skills.writer.generate_report",
        new=AsyncMock(return_value="report"),
    ) as mock_generate:
        await generator.write_report()
    assert mock_generate.await_args.kwargs["prompt_family"] is family


@pytest.mark.asyncio
async def test_write_report_without_prompt_family_keeps_default():
    generator = _make_generator()
    with patch(
        "gpt_researcher.skills.writer.generate_report",
        new=AsyncMock(return_value="report"),
    ) as mock_generate:
        await generator.write_report()
    assert "prompt_family" not in mock_generate.await_args.kwargs
