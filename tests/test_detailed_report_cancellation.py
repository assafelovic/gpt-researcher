"""A failed detailed report must finish the subtopic work it started."""

import asyncio
from unittest.mock import AsyncMock

import pytest

from backend.report_type.detailed_report.detailed_report import DetailedReport


@pytest.mark.parametrize("error", [ValueError("research failed"), asyncio.CancelledError()])
async def test_subtopic_failure_waits_for_sibling_cleanup(error):
    report = DetailedReport.__new__(DetailedReport)
    started = asyncio.Event()
    stopped = asyncio.Event()

    async def research(subtopic):
        if subtopic["task"] == "failing":
            await started.wait()
            raise error
        started.set()
        try:
            await asyncio.Event().wait()
        finally:
            await asyncio.sleep(0)
            stopped.set()

    report._research_subtopic = research
    report._write_subtopic_report = AsyncMock()
    with pytest.raises(type(error)) as exc:
        await report._generate_subtopic_reports([{"task": "slow"}, {"task": "failing"}])

    assert stopped.is_set()
    if isinstance(error, ValueError):
        assert exc.value is error
    report._write_subtopic_report.assert_not_awaited()


@pytest.mark.parametrize("failure_first", [False, True])
async def test_report_cancellation_does_not_interrupt_subtopic_cleanup(failure_first):
    report = DetailedReport.__new__(DetailedReport)
    started = asyncio.Event()
    cleaning = asyncio.Event()
    release = asyncio.Event()
    stopped = asyncio.Event()

    async def research(subtopic):
        if subtopic["task"] == "fast":
            await started.wait()
            if failure_first:
                raise ValueError("research failed")
            await asyncio.Event().wait()
        started.set()
        try:
            await asyncio.Event().wait()
        finally:
            cleaning.set()
            await release.wait()
            stopped.set()

    report._research_subtopic = research
    task = asyncio.create_task(report._generate_subtopic_reports([{"task": "fast"}, {"task": "slow"}]))
    try:
        await started.wait()
        if failure_first:
            await cleaning.wait()
        task.cancel()
        await cleaning.wait()
        # Let the fast sibling's cancellation reach the report first.
        await asyncio.sleep(0)
    finally:
        release.set()
        await asyncio.gather(task, return_exceptions=True)

    assert task.cancelled()
    assert stopped.is_set()
