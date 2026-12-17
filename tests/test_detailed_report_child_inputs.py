"""Detailed report sections must retain the caller's configuration and documents."""

import asyncio
import json
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from backend.report_type import DetailedReport
from gpt_researcher import GPTResearcher
from gpt_researcher.config.variables.default import DEFAULT_CONFIG
from gpt_researcher.document import DocumentLoader, OnlineDocumentLoader
from gpt_researcher.skills.researcher import ResearchConductor


@pytest.fixture
def offline_report(monkeypatch):
    # Keep the real constructors, Config, conductor routing and report assembly.
    # Replace only agent/model generation, document I/O and external searching.
    for key in DEFAULT_CONFIG:
        monkeypatch.delenv(key, raising=False)
    monkeypatch.delenv("CONFIG_PATH", raising=False)
    monkeypatch.setattr(
        "gpt_researcher.agent.choose_agent",
        AsyncMock(return_value=("Research agent", "Research role")),
    )
    monkeypatch.setattr(
        GPTResearcher,
        "get_subtopics",
        AsyncMock(
            return_value=SimpleNamespace(
                subtopics=[
                    SimpleNamespace(task="First section"),
                    SimpleNamespace(task="Second section"),
                ]
            )
        ),
    )
    for method, result in (
        ("write_introduction", "Introduction"),
        ("get_draft_section_titles", "## Findings"),
        ("get_similar_written_contents_by_draft_section_titles", []),
        ("write_report", "## Findings\n\nSection content."),
        ("write_report_conclusion", "Conclusion"),
    ):
        monkeypatch.setattr(GPTResearcher, method, AsyncMock(return_value=result))

    researchers, document_loads = [], []

    async def search(conductor, query, documents, query_domains=None):
        researchers.append(conductor.researcher)
        return ["Offline context"]

    async def online_documents(loader):
        document_loads.append(("online", loader.urls))
        return [{"raw_content": "Document text", "url": loader.urls[0]}]

    async def local_documents(loader):
        document_loads.append(("local", loader.path))
        return [{"raw_content": "Local text", "url": "notes.txt"}]

    monkeypatch.setattr(ResearchConductor, "_get_context_by_web_search", search)
    monkeypatch.setattr(OnlineDocumentLoader, "load", online_documents)
    monkeypatch.setattr(DocumentLoader, "load", local_documents)
    return researchers, document_loads


def test_default_inputs_are_local_to_each_report(offline_report):
    first = DetailedReport("First", "detailed_report", "web")
    second = DetailedReport("Second", "detailed_report", "web")

    first.source_urls.append("https://example.org/first")
    first.document_urls.append("https://example.org/notes.txt")
    first.query_domains.append("example.org")
    first.subtopics.append({"task": "First only"})

    for report in (second, DetailedReport("Third", "detailed_report", "web")):
        assert report.source_urls == []
        assert report.document_urls == []
        assert report.query_domains == []
        assert report.subtopics == []
        assert report.gpt_researcher.source_urls == []
        assert report.global_urls == set()


def test_explicit_source_list_can_be_populated_after_construction(offline_report):
    sources = []
    report = DetailedReport("Topic", "detailed_report", "web", source_urls=sources)

    sources.append("https://example.org/topic")

    assert report.source_urls == sources
    assert report.gpt_researcher.source_urls == sources


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "configuration", ["explicit", "environment", "defaults", "override"]
)
async def test_subtopics_keep_report_configuration(
    tmp_path, monkeypatch, offline_report, configuration
):
    config = tmp_path / "report.json"
    config.write_text(json.dumps({"LANGUAGE": "japanese", "TOTAL_WORDS": 321}))
    config_path = None
    if configuration in {"explicit", "override"}:
        config_path = str(config)
    elif configuration == "environment":
        monkeypatch.setenv("CONFIG_PATH", str(config))
    if configuration == "override":
        monkeypatch.setenv("LANGUAGE", "french")
        monkeypatch.setenv("TOTAL_WORDS", "654")

    report = DetailedReport("Topic", "detailed_report", "web", config_path=config_path)
    expected = (
        report.gpt_researcher.cfg.language,
        report.gpt_researcher.cfg.total_words,
    )
    assert (
        expected
        == {
            "explicit": ("japanese", 321),
            "environment": ("japanese", 321),
            "defaults": (DEFAULT_CONFIG["LANGUAGE"], DEFAULT_CONFIG["TOTAL_WORDS"]),
            "override": ("french", 654),
        }[configuration]
    )
    result = await report.run()

    researchers, _ = offline_report
    assert len(researchers) == 3
    assert [researcher.query for researcher in researchers] == [
        "Topic",
        "First section",
        "Second section",
    ]
    assert [(r.cfg.language, r.cfg.total_words) for r in researchers] == [expected] * 3
    assert result.count("Section content.") == 2


@pytest.mark.asyncio
@pytest.mark.parametrize("document_urls", [None, [], ["https://example.com/notes.txt"]])
async def test_hybrid_subtopics_keep_report_documents(offline_report, document_urls):
    report = DetailedReport(
        "Topic", "detailed_report", "hybrid", document_urls=document_urls
    )
    await report.run()

    researchers, document_loads = offline_report
    # Hybrid research runs a document pass and a web pass for each researcher.
    assert len(researchers) == 6
    expected = (
        ("online", document_urls)
        if document_urls
        else ("local", report.gpt_researcher.cfg.doc_path)
    )
    assert document_loads == [expected] * 3


@pytest.mark.asyncio
@pytest.mark.parametrize("report_source", ["web", "local"])
async def test_document_urls_do_not_change_non_hybrid_source(
    offline_report, report_source
):
    report = DetailedReport(
        "Topic",
        "detailed_report",
        report_source,
        document_urls=["https://example.com/notes.txt"],
    )
    await report.run()

    researchers, document_loads = offline_report
    assert len(researchers) == 3
    expected = (
        [("local", report.gpt_researcher.cfg.doc_path)] * 3
        if report_source == "local"
        else []
    )
    assert document_loads == expected


@pytest.mark.asyncio
@pytest.mark.parametrize("complement", [False, True])
async def test_subtopics_reuse_explicit_source_pages(
    offline_report, monkeypatch, complement
):
    sources = ["https://example.org/first", "https://example.org/second"]
    fetched = []
    sections = {}

    async def scrape(urls, *args, **kwargs):
        fetched.extend(urls)
        return [
            {"url": url, "raw_content": f"Evidence from {url.rsplit('/', 1)[1]}"}
            for url in urls
        ], []

    async def search(conductor, query, *args):
        assert complement
        if query == "Topic":
            conductor.researcher.add_research_sources(
                [{"url": "https://example.org/other", "raw_content": "Parent only"}]
            )
        return f"Web results for {query}"

    async def write(researcher, **kwargs):
        sections[researcher.query] = researcher.context
        return "## Findings\n\nSection content."

    monkeypatch.setattr("gpt_researcher.skills.browser.scrape_urls", scrape)
    monkeypatch.setattr(ResearchConductor, "_get_context_by_web_search", search)
    monkeypatch.setattr(GPTResearcher, "write_report", write)
    report = DetailedReport(
        "Topic",
        "detailed_report",
        "web",
        source_urls=sources,
        complement_source_urls=complement,
    )
    result = await report.run()

    assert set(sections) == {"First section", "Second section"}
    for query, context in sections.items():
        assert "Evidence from first" in context
        assert "Evidence from second" in context
        assert "Parent only" not in context
        assert (f"Web results for {query}" in context) == complement
    assert fetched == sources
    for url in sources:
        assert result.count(f"[{url}]({url})") == 1


@pytest.mark.asyncio
@pytest.mark.parametrize("sources", [[], ["https://example.org/supplied"]])
async def test_concurrent_subtopics_deduplicate_discovered_urls(
    offline_report, monkeypatch, sources
):
    discovered = "https://example.org/discovered"
    claimed = []
    both_searching = asyncio.Barrier(2)

    async def search(conductor, query, *args):
        if query != "Topic":
            # Let both sections start before either claims the same search result.
            await asyncio.wait_for(both_searching.wait(), timeout=5)
            claimed.extend(await conductor._get_new_urls([*sources, discovered]))
        return "Web context"

    monkeypatch.setattr(ResearchConductor, "_get_context_by_web_search", search)
    monkeypatch.setattr(
        "gpt_researcher.skills.browser.scrape_urls", AsyncMock(return_value=([], []))
    )
    report = DetailedReport(
        "Topic",
        "detailed_report",
        "web",
        source_urls=sources,
        complement_source_urls=bool(sources),
    )
    await report.run()

    assert claimed == [discovered]
    assert report.global_urls == {*sources, discovered}
