"""DetailedReport must forward caller-provided subtopics to the parent researcher."""

import json
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from langchain_core.runnables import RunnableLambda

from backend.report_type import DetailedReport
from gpt_researcher import GPTResearcher
from gpt_researcher.skills.researcher import ResearchConductor


def test_detailed_report_forwards_subtopics_to_parent_researcher():
    subtopics = [{"task": "Recycling cost"}, {"task": "Durability"}]

    report = DetailedReport(
        query="Compare materials",
        report_type="detailed_report",
        report_source="web",
        subtopics=subtopics,
    )

    assert report.subtopics == subtopics
    assert report.gpt_researcher.subtopics == subtopics


def test_detailed_report_default_subtopics_is_empty():
    report = DetailedReport(
        query="Compare materials",
        report_type="detailed_report",
        report_source="web",
    )

    assert report.gpt_researcher.subtopics == []


@pytest.mark.asyncio
async def test_detailed_report_includes_subtopics_in_outline_prompt(monkeypatch):
    marker = "SEED_TOPIC_5107"
    seeds = [{"task": marker}]
    prompts = []

    def respond(prompt):
        prompts.append(prompt.to_string())
        return json.dumps({"subtopics": [{"task": "Offline section"}]})

    provider = SimpleNamespace(llm=RunnableLambda(respond))

    monkeypatch.setattr(
        "gpt_researcher.utils.llm.get_llm",
        lambda *args, **kwargs: provider,
    )
    monkeypatch.setattr(
        "gpt_researcher.agent.choose_agent",
        AsyncMock(return_value=("Offline", "Researcher")),
    )
    monkeypatch.setattr(
        ResearchConductor,
        "_get_context_by_web_search",
        AsyncMock(return_value="Fixed context"),
    )
    for method, result in (
        ("write_introduction", "Introduction"),
        ("get_draft_section_titles", "## Findings"),
        ("get_similar_written_contents_by_draft_section_titles", []),
        ("write_report", "## Findings\n\nOffline section."),
        ("write_report_conclusion", "Conclusion"),
    ):
        monkeypatch.setattr(GPTResearcher, method, AsyncMock(return_value=result))

    # Control: GPTResearcher receives the suggestions directly.
    direct = GPTResearcher(
        query="Compare materials",
        subtopics=seeds.copy(),
        verbose=False,
    )
    direct.context = "Fixed context"
    direct_result = await direct.get_subtopics()
    assert direct_result.subtopics[0].task == "Offline section"

    # Compare DetailedReport without and with caller-provided subtopics.
    for extra_kwargs in ({}, {"subtopics": seeds.copy()}):
        report = DetailedReport(
            query="Compare materials",
            report_source="web",
            report_type="detailed_report",
            **extra_kwargs,
        )
        assert "Offline section." in await report.run()

    assert len(prompts) == 3
    direct_prompt, omitted_prompt, provided_prompt = prompts

    assert marker in direct_prompt
    assert marker not in omitted_prompt
    assert marker in provided_prompt
    assert omitted_prompt != provided_prompt
