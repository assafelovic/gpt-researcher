"""Hybrid research coordinates the local and web passes and joins their context."""

import asyncio
from types import SimpleNamespace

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
@pytest.mark.parametrize("error", [TimeoutError("search failed"), asyncio.CancelledError()])
async def test_hybrid_failure_waits_for_the_other_pass(monkeypatch, error):
    conductor = _conductor(monkeypatch, PromptFamily, "", "")
    started = asyncio.Event()
    release = asyncio.Event()
    stopped = asyncio.Event()

    async def search(query, scraped_data, query_domains):
        if not scraped_data:
            await started.wait()
            raise error
        started.set()
        try:
            await release.wait()
        finally:
            await asyncio.sleep(0)
            stopped.set()

    conductor._get_context_by_web_search = search
    try:
        with pytest.raises(type(error)) as exc:
            await conductor.conduct_research()
        assert stopped.is_set()
        if isinstance(error, TimeoutError):
            assert exc.value is error
    finally:
        release.set()


@pytest.mark.asyncio
async def test_disconnect_during_hybrid_cleanup_preserves_cancellation(monkeypatch):
    conductor = _conductor(monkeypatch, PromptFamily, "", "")
    started = asyncio.Event()
    cleaning = asyncio.Event()
    release = asyncio.Event()
    stopped = asyncio.Event()

    async def search(query, scraped_data, query_domains):
        if scraped_data:
            await started.wait()
            raise TimeoutError("local search failed")
        started.set()
        try:
            await release.wait()
        finally:
            cleaning.set()
            await release.wait()
            stopped.set()

    conductor._get_context_by_web_search = search
    task = asyncio.create_task(conductor.conduct_research())
    cleanup_started = asyncio.create_task(cleaning.wait())
    try:
        await asyncio.wait([task, cleanup_started], return_when=asyncio.FIRST_COMPLETED)
        assert cleaning.is_set()
        task.cancel()
        await asyncio.sleep(0)
    finally:
        release.set()
        cleanup_started.cancel()
        await asyncio.gather(task, cleanup_started, return_exceptions=True)

    assert task.cancelled()
    assert stopped.is_set()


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
