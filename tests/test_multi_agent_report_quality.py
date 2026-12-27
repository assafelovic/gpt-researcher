"""Exercise the real multi-agent graph and publisher with offline model boundaries."""

from datetime import date
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from langchain_core.documents import Document

from gpt_researcher.prompts import PromptFamily
from gpt_researcher.skills.researcher import ResearchConductor
from multi_agents.agents import ChiefEditorAgent, PublisherAgent
from multi_agents.agents import editor, fact_checker, researcher, visualizer, writer
from multi_agents.agents.report_policy import (
    layout_errors, output_constraints, publication_errors, relevant_evidence, selected_evidence, supported_references,
)


@pytest.fixture
def workflow(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("LANGSMITH_TRACING", "false")
    monkeypatch.setenv("LANGCHAIN_TRACING_V2", "false")

    async def run(query, output, copies, verdicts=(), context=None, **options):
        class OfflineResearcher:
            def __init__(self, query, **kwargs):
                self.query = query

            async def conduct_research(self):
                if context is not None:
                    return context
                return [f"Source: https://example.org/{self.query[:1]}\nSelected {self.query[:1]} passage"]

            async def write_report(self, **kwargs):
                return f"Draft for {self.query}"

        monkeypatch.setattr(researcher, "GPTResearcher", OfflineResearcher)
        monkeypatch.setattr(editor, "call_model", AsyncMock(return_value={
            "title": "Generated title", "date": "today", "sections": ["Alpha", "Beta"], "output": output,
        }))
        monkeypatch.setattr(writer, "call_model", AsyncMock(side_effect=copies))
        monkeypatch.setattr(fact_checker, "call_model", AsyncMock(side_effect=verdicts))
        monkeypatch.setattr(visualizer, "call_model", AsyncMock(return_value="None"))
        chief = ChiefEditorAgent({"query": query, "max_sections": 2, "model": "mock", **options})
        result = await chief.init_research_team().compile().ainvoke({"task": chief.task})
        files = list(Path(chief.output_dir).glob("*.md"))
        assert len(files) == 1 and files[0].read_text() == result["report"]
        return result

    return run


@pytest.mark.asyncio
async def test_empty_evidence_abstains_even_with_model_written_drafts(workflow):
    state = await workflow("Only papers retrieved, otherwise NODATA", {}, [], context=["", "  "])
    assert state["report"] == "NODATA"
    assert state["sources"] == []
    writer.call_model.assert_not_awaited()
    fact_checker.call_model.assert_not_awaited()
    visualizer.call_model.assert_not_awaited()


@pytest.mark.asyncio
async def test_fact_check_updates_only_the_flagged_section_then_checks_it_again(workflow):
    query = "Compare observational evidence and trials. Distinguish guidance from estimates."
    source = "[Study](https://example.org/A)"
    state = await workflow(query, {}, [
        {"introduction": "Intro", "sources": [source, "DOI 10.1234/unseen"]},
        {"introduction": "Revised", "section_updates": {"Alpha": "No supported offset.", "Extra": "new"},
         "sources": [source], "task": {}, "evidence": [], "abstained": True},
    ], ["Alpha: remove the unsupported temperature range.", "None"])
    assert state["task"]["query"] == query
    assert state["research_data"] == [{"Alpha": "No supported offset."}, {"Beta": "Draft for Beta"}]
    assert "Draft for Alpha" not in state["report"]
    assert "Unresolved fact-check findings" not in state["report"]
    assert state["sources"] == [source]
    first = fact_checker.call_model.await_args_list[0].args[0][1]["content"]
    assert query in first and date.today().isoformat() in first and source in first
    assert "Selected A passage" in first and "Selected B passage" in first
    assert "No supported offset." in fact_checker.call_model.await_args.args[0][1]["content"]
    assert "section_updates" in writer.call_model.await_args.args[0][1]["content"]


@pytest.mark.asyncio
async def test_exact_headings_skip_standard_report_shell(workflow):
    headings = ["Overview", "Efficiency", "Stability"]
    answer = "\n\n".join(f"## {h}\nEvidence." for h in headings)
    state = await workflow("Use only Overview, Efficiency, Stability", {"headings": headings},
                           [{"custom_report": answer}], ["None"])
    assert state["report"] == answer
    assert answer in fact_checker.call_model.await_args.args[0][1]["content"]
    visualizer.call_model.assert_not_awaited()


@pytest.mark.asyncio
async def test_rejects_overlong_brief_and_publishes_only_the_corrected_copy(workflow):
    brief = "- First\n- Second\n- Third\n\nIn summary, evidence is limited."
    state = await workflow(
        "Fewer than 150 words, three bullets, end with a sentence beginning In summary",
        {"bullets": 3, "final_prefix": "In summary", "max_words": 150},
        [{"custom_report": "word " * 150}, {"custom_report": brief}], ["None"],
    )
    assert "at most 149 words" in writer.call_model.await_args.args[0][1]["content"]
    assert state["report"] == brief
    assert state["fact_check_revision_count"] == 1


@pytest.mark.asyncio
async def test_no_unverified_doi_after_revision_cap(workflow):
    with pytest.raises(ValueError, match="identifiers absent"):
        await workflow("Write a short brief", {"custom_layout": True},
                       [{"custom_report": "A paper: 10.1234/invented"}], max_fact_check_revisions=0)
    assert not list(Path("outputs").rglob("*.md"))


@pytest.mark.asyncio
@pytest.mark.parametrize("origin", ["parallel", "complement", "curated"])
async def test_cited_passage_keeps_its_source_across_research_steps(monkeypatch, origin):
    before = {"Title": "Intro", "Source": "https://example.org/a", "Content": "x" * 100_100}
    cited = {"Title": "Trial", "Source": "https://example.org/b", "Content": "Trial measured 11 units."}
    after = {"Title": "Review", "Source": "https://example.org/c", "Content": "Review measured 22 units."}
    pages = [before, cited, after]

    def render(rows):
        return PromptFamily.pretty_print_docs([
            Document(page_content=r["Content"], metadata={"source": r["Source"], "title": r["Title"]})
            for r in rows
        ])

    agent = SimpleNamespace(
        query="Results", agent="agent", role="role", verbose=False, retrievers=[object],
        source_urls=[] if origin == "parallel" else [before["Source"]], query_domains=[],
        complement_source_urls=origin == "complement", report_source="web", report_type="subtopic_report",
        cfg=SimpleNamespace(curate_sources=origin == "curated"),
        source_curator=SimpleNamespace(curate_sources=AsyncMock(return_value=pages)),
    )
    conductor = ResearchConductor(agent)
    conductor.json_handler = None
    conductor._get_context_by_urls = AsyncMock(return_value=render([before]))
    conductor._get_initial_search_results = AsyncMock(return_value=[])
    groups = [[row] for row in pages] if origin == "parallel" else [pages[1:]]
    conductor.plan_research = AsyncMock(return_value=[group[0]["Title"] for group in groups])
    conductor._process_sub_query = AsyncMock(side_effect=[render(group).strip() for group in groups])
    evidence = selected_evidence(await conductor.conduct_research())
    state = {
        "task": {"query": "Results"}, "title": "Results", "evidence": [evidence],
        "research_data": [{"Trial": f"See {cited['Source']}"}],
    }

    monkeypatch.setattr(writer, "call_model", AsyncMock(return_value={}))
    monkeypatch.setattr(fact_checker, "call_model", AsyncMock(return_value="None"))
    await writer.WriterAgent().write_sections(state)
    await fact_checker.FactCheckerAgent().check_facts(state)
    for model in (writer.call_model, fact_checker.call_model):
        prompt = model.await_args.args[0][1]["content"]
        assert render([cited]).strip() in prompt
        assert after["Content"] not in prompt


def test_fact_checker_evidence_starts_with_the_cited_sources():
    filler = "\n".join(f"Source: https://example.org/{n}\nTitle: T\nContent: {'x' * 5000}" for n in range(8))
    cited = "Source: https://example.org/cited\nTitle: Cited\nContent: Reefs bleach at 4 DHW."
    evidence = [
        {"topic": "Alpha", **selected_evidence(f"{filler}\n{cited}")},
        {"topic": "Beta", **selected_evidence(cited)},
        {"topic": "Gamma", **selected_evidence("")},
    ]
    text = relevant_evidence(evidence, "4 DHW ([Cited](https://www.example.org/cited#s))", limit=12_000)
    assert text.startswith(cited)
    assert text.count("Reefs bleach at 4 DHW.") == 1
    assert "Nothing was retrieved for: Gamma" in text
    assert "more retrieved passages are not shown" in text
    assert len(text) < 12_300
    assert filler.split("\n")[0] in relevant_evidence(evidence, "")


def test_standard_report_with_an_unknown_link_is_published_with_a_warning():
    state = {
        "headers": {"title": "T"}, "introduction": "See https://example.org/unseen",
        "evidence": [selected_evidence("Source: https://example.org/a")],
    }
    layout = PublisherAgent(".").generate_layout(state)
    assert "## Unresolved fact-check findings" in layout
    assert "https://example.org/unseen" in layout.split("See ")[0]

    state["fact_check_notes"] = "\n".join(publication_errors(state))
    assert PublisherAgent(".").generate_layout(state).count("Remove or correct identifiers") == 1


def test_identifier_check_uses_selected_text_not_generated_draft():
    evidence = [selected_evidence("Source: https://example.org/a(b)\nStudy DOI: 10.1234/real")]
    good = "[Study](https://example.org/a(b)) https://doi.org/10.1234/REAL"
    bad = "[Study](https://example.org/a(b)) 10.1234/unseen"
    assert supported_references([good, bad], evidence) == [good]
    assert not publication_errors({"research_data": [{"Study": good}], "evidence": evidence})
    assert publication_errors({"research_data": [{"Study": bad}], "evidence": evidence})


@pytest.mark.parametrize("citation", [
    "[1](https://example.org/a)[2](https://example.org/b)",
    "([A](https://example.org/a),[B](https://example.org/b))",
    "([A](https://example.org/a))([B](https://example.org/b))",
    "**[A](https://example.org/a)**",
    "*([A](https://example.org/a))*",
    "| https://example.org/a|text |",
    "`https://example.org/a`",
    "See https://example.org/a?",
    "[A](https://example.org/a#results)",
    "[A](http://www.example.org/a/)",
    "**10.1234/real**",
    "[Study](https://doi.org/10.1234/real)[B](https://example.org/b)",
])
def test_markdown_around_a_retrieved_source_does_not_block_publication(citation):
    evidence = [selected_evidence(
        "Source: https://example.org/a\nSource: https://example.org/b\nStudy DOI: 10.1234/real")]
    assert publication_errors({"introduction": citation, "evidence": evidence}) == []
    invented = citation.replace("example.org/a", "example.org/unseen").replace("10.1234/real", "10.1234/unseen")
    assert publication_errors({"introduction": invented, "evidence": evidence})


def test_word_limit_on_one_part_does_not_cap_the_whole_report():
    query = "Write a 2000 word report with an abstract under 150 words"
    assert output_constraints({"output": {}}, query) == {}
    assert output_constraints({"output": {"max_words": 150}}, "Answer in under 150 words")["max_words"] == 149
    both = "At most 3000 words, with an abstract under 150 words"
    assert output_constraints({"output": {"max_words": 3000}}, both)["max_words"] == 3000


def test_invalid_constraints_and_unresolved_custom_copy_do_not_silently_publish():
    assert output_constraints({"output": {"max_words": True, "headings": ["made up"]}}, "Topic") == {}
    assert len(layout_errors("## New\n- one", {"headings": ["Only"], "bullets": 2, "final_prefix": "End"})) == 3
    with pytest.raises(ValueError, match="unresolved"):
        PublisherAgent(".").generate_layout({"custom_report": "Brief", "fact_check_notes": "Not verified"})
