"""Hybrid research must not join an empty pass's [] into the report context."""

from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from langchain_core.documents import Document

from gpt_researcher.prompts import Granite33PromptFamily, Granite3PromptFamily, PromptFamily
from gpt_researcher.skills import researcher as researcher_module
from gpt_researcher.skills.researcher import ResearchConductor


class _Documents:
    def __init__(self, *args, **kwargs):
        pass

    async def load(self):
        return [{"raw_content": "local text", "url": "local.txt"}]


def _conductor(monkeypatch, prompt_family, docs_context, web_context):
    if monkeypatch is not None:
        monkeypatch.setattr(researcher_module, "DocumentLoader", _Documents)
    researcher = SimpleNamespace(
        query="q",
        verbose=False,
        websocket=None,
        agent="agent",
        role="role",
        source_urls=None,
        document_urls=None,
        complement_source_urls=False,
        report_source="hybrid",
        cfg=SimpleNamespace(doc_path="docs", curate_sources=False),
        vector_store=None,
        prompt_family=prompt_family,
        retrievers=[],
        query_domains=[],
        headers={},
        parent_query="",
        context=None,
        get_costs=lambda: 0,
    )
    conductor = ResearchConductor(researcher)

    async def search(query, scraped_data=None, query_domains=None):
        return docs_context if scraped_data else web_context

    conductor._get_context_by_web_search = search
    return conductor


@pytest.mark.asyncio
async def test_empty_local_pass_is_not_rendered_as_a_list(monkeypatch):
    conductor = _conductor(monkeypatch, PromptFamily, [], "web text")

    context = await conductor.conduct_research()

    assert "[]" not in context
    assert "web text" in context


@pytest.mark.asyncio
async def test_empty_pass_does_not_crash_granite_family(monkeypatch):
    conductor = _conductor(monkeypatch, Granite33PromptFamily, [], "web text")

    context = await conductor.conduct_research()

    assert "web text" in context


@pytest.mark.asyncio
async def test_two_empty_passes_leave_the_context_empty(monkeypatch):
    conductor = _conductor(monkeypatch, PromptFamily, [], [])

    assert not await conductor.conduct_research()


@pytest.mark.asyncio
@pytest.mark.parametrize("empty_pass", ["local", "web"])
async def test_granite3_keeps_the_nonempty_pass_intact(monkeypatch, empty_pass):
    family = Granite3PromptFamily
    first = family.pretty_print_docs([Document(page_content="quoted\n<|end_of_text|> marker")])
    second = family.pretty_print_docs([Document(page_content="another query")])
    context = f"{first} {second}"
    local, web = ([], context) if empty_pass == "local" else (context, [])
    conductor = _conductor(monkeypatch, family, local, web)

    assert await conductor.conduct_research() == context


@pytest.mark.parametrize("appendix", ["", "\n\nExtra text\n\n*Source: Appendix (mcp://example)*"])
def test_granite3_preserves_both_formatted_passes(appendix):
    family = Granite3PromptFamily
    local = family.pretty_print_docs([Document(page_content="local")])
    web = family.pretty_print_docs([Document(page_content="web")]) + appendix

    assert family.join_local_web_documents(local, web) == f"{local}\n\n{web}"


def test_granite3_wraps_only_unformatted_context():
    family = Granite3PromptFamily
    prefix = "<|start_of_role|>documents<|end_of_role|>\n"
    suffix = "\n<|end_of_text|>"
    web = family.pretty_print_docs([Document(page_content="web")])

    assert family.join_local_web_documents("a", "b") == f"{prefix}a\n\nb{suffix}"
    assert family.join_local_web_documents("a", web) == f"{prefix}a{suffix}\n\n{web}"


def test_granite3_keeps_documents_after_an_mcp_only_query():
    family = Granite3PromptFamily
    local = family.pretty_print_docs([Document(page_content="local")])
    web = family.pretty_print_docs([Document(page_content="web")])
    mixed = f"MCP text\n\n*Source: item (mcp://example)* {web}"

    assert family.join_local_web_documents(local, mixed) == f"{local}\n\n{mixed}"


@pytest.mark.asyncio
@pytest.mark.parametrize("complement", [False, True])
@pytest.mark.parametrize("source", ["local", "langchain", "empty"])
async def test_hybrid_with_supplied_urls(tmp_path, source, complement):
    conductor = _conductor(None, PromptFamily, "", "")
    researcher = conductor.researcher
    researcher.source_urls = ["https://example.org/page"]
    researcher.complement_source_urls = complement
    researcher.cfg.doc_path = tmp_path
    if source == "local":
        (tmp_path / "note.txt").write_text("private fact")
    elif source == "langchain":
        researcher.documents = [Document(page_content="private fact", metadata={"source": "note.txt"})]

    async def select(query, pages):
        return pages[0]["raw_content"]

    researcher.context_manager = SimpleNamespace(get_similar_content_by_query=select)
    conductor._get_context_by_urls = AsyncMock(return_value="selected page")
    conductor._get_context_by_web_search = AsyncMock(return_value="extra page")

    context = await conductor.conduct_research()

    assert "selected page" in context
    assert ("private fact" in context) == (source != "empty")
    assert ("extra page" in context) == complement
    conductor._get_context_by_urls.assert_awaited_once_with(researcher.source_urls)
    assert conductor._get_context_by_web_search.await_count == int(complement)


@pytest.mark.asyncio
async def test_hybrid_reuses_supplied_page_without_refetching(tmp_path):
    conductor = _conductor(None, PromptFamily, "", "")
    researcher = conductor.researcher
    url = "https://example.org/page"
    researcher.source_urls = [url]
    researcher.report_type = "research_report"
    researcher.cfg.doc_path = tmp_path
    researcher.visited_urls = {url}
    researcher.get_research_sources = lambda: [{"url": url, "raw_content": "saved page"}]
    researcher.scraper_manager = SimpleNamespace(browse_urls=AsyncMock())

    async def select(query, pages):
        return " ".join(page["raw_content"] for page in pages)

    researcher.context_manager = SimpleNamespace(get_similar_content_by_query=select)
    assert await conductor.conduct_research() == "saved page"
    researcher.scraper_manager.browse_urls.assert_not_awaited()
