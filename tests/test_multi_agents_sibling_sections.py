"""#1495: sections are researched in parallel, so each writer is told what the
other sections cover. Runs the real editor LangGraph workflow, because a key
missing from DraftState is silently dropped between nodes."""

import asyncio
from unittest.mock import AsyncMock

import pytest

from multi_agents.agents import editor as editor_mod
from multi_agents.agents import researcher as researcher_mod
from multi_agents.agents import reviewer as reviewer_mod


class FakeGPTResearcher:
    written = {}

    def __init__(self, query, **kwargs):
        self.query = query

    async def conduct_research(self):
        return []

    async def write_report(self, existing_headers=None, **kwargs):
        FakeGPTResearcher.written[self.query] = existing_headers
        return f"report on {self.query}"


def test_each_parallel_section_is_told_about_its_siblings(monkeypatch):
    monkeypatch.setattr(researcher_mod, "GPTResearcher", FakeGPTResearcher)
    FakeGPTResearcher.written = {}

    editor = editor_mod.EditorAgent()
    state = {
        "task": {"query": "Solid-state batteries", "follow_guidelines": False, "verbose": False},
        "title": "Solid-state batteries",
        "sections": ["Materials", "Manufacturing", "Market outlook"],
    }
    result = asyncio.run(editor.run_parallel_research(state))

    assert len(result["research_data"]) == 3
    for section in state["sections"]:
        siblings = [h["subtopic task"] for h in FakeGPTResearcher.written[section]]
        assert siblings == [s for s in state["sections"] if s != section]


def test_single_section_has_no_siblings():
    editor = editor_mod.EditorAgent()
    task_input = editor._create_task_input({"task": {}}, "Only", "T", ["Only"])
    assert task_input["sibling_sections"] == []


@pytest.mark.parametrize("disconnect", [False, True])
async def test_failed_review_stops_sibling_research_before_returning(monkeypatch, disconnect):
    started = asyncio.Event()
    cleaning = asyncio.Event()
    release = asyncio.Event()
    cleaned_up = asyncio.Event()

    class Researcher(FakeGPTResearcher):
        async def conduct_research(self):
            if self.query == "Materials":
                started.set()
                try:
                    await asyncio.Event().wait()
                finally:
                    cleaning.set()
                    await release.wait()
                    cleaned_up.set()
            return []

    async def exhausted_review(*args, **kwargs):
        await started.wait()
        return None

    monkeypatch.setattr(FakeGPTResearcher, "written", {})
    monkeypatch.setattr(researcher_mod, "GPTResearcher", Researcher)
    monkeypatch.setattr(reviewer_mod, "call_model", exhausted_review)
    state = {
        "task": {"query": "Batteries", "follow_guidelines": True},
        "title": "Batteries",
        "sections": ["Materials", "Manufacturing"],
    }
    report = asyncio.create_task(editor_mod.EditorAgent().run_parallel_research(state))
    if disconnect:
        try:
            await asyncio.wait_for(cleaning.wait(), timeout=5)
            report.cancel()
        finally:
            release.set()
        with pytest.raises(asyncio.CancelledError):
            await report
    else:
        release.set()
        with pytest.raises(RuntimeError, match="no usable review"):
            await report

    assert cleaned_up.is_set()


@pytest.mark.parametrize(("method", "result"), [
    ("conduct_research", TimeoutError("search failed")),
    ("write_report", RuntimeError("writing failed")),
    ("write_report", None),
    ("write_report", "   "),
])
async def test_failed_section_never_reaches_review(monkeypatch, method, result):
    async def fail(*args, **kwargs):
        if isinstance(result, Exception):
            raise result
        return result

    monkeypatch.setattr(researcher_mod, "GPTResearcher", FakeGPTResearcher)
    monkeypatch.setattr(FakeGPTResearcher, method, fail)
    review = AsyncMock(return_value="None")
    monkeypatch.setattr(reviewer_mod, "call_model", review)
    state = {
        "task": {"query": "Batteries", "follow_guidelines": True},
        "title": "Batteries",
        "sections": ["Materials"],
    }

    with pytest.raises((TimeoutError, RuntimeError)) as error:
        await editor_mod.EditorAgent().run_parallel_research(state)
    if isinstance(result, Exception):
        assert error.value is result
    else:
        assert "no usable draft" in str(error.value)
    review.assert_not_awaited()
