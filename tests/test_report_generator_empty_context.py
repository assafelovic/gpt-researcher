"""The writer can see the final context but cannot infer how many searches succeeded."""

from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import pytest

from gpt_researcher.skills.writer import ReportGenerator


@pytest.mark.asyncio
@pytest.mark.parametrize("context", [[], "", [" ", "\n"]])
async def test_empty_context_does_not_imply_retrieval_failed(context):
    researcher = SimpleNamespace(
        query="award winner",
        cfg=SimpleNamespace(agent_role="researcher"),
        report_type="research_report",
        report_source="web",
        tone="objective",
        websocket=None,
        headers={},
        verbose=False,
        get_research_images=lambda: [],
        add_costs=lambda *args: None,
        kwargs={},
        # A fetched page can be filtered out before the report is written.
        research_sources=[] if context == "" else [{"url": "https://example.org/awards"}],
        context=context,
    )
    writer = ReportGenerator(researcher)
    with patch("gpt_researcher.skills.writer.generate_report", new_callable=AsyncMock) as generate:
        report = await writer.write_report()

        generate.assert_not_awaited()
        assert researcher.query in report
        assert "no usable source material" in report.lower()
        assert "no sources were retrieved" not in report.lower()

        generate.return_value = "report from supplied evidence"
        assert await writer.write_report(ext_context="award results") == generate.return_value
        generate.assert_awaited_once()
        assert generate.await_args.kwargs["context"] == "award results"
