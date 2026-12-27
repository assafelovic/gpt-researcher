"""A run that reaches its research budget still reports on what it already has.

Everything above the network is real: only search, scraping and the LLM provider
are replaced, so these cover the path from planning to the writer's prompt. :-)
"""

import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

import backend.report_type.detailed_report.detailed_report as detailed_report
from gpt_researcher import GPTResearcher
from gpt_researcher.context import select
from gpt_researcher.mcp.research import MCPResearchSkill
from gpt_researcher.skills.browser import BrowserManager
from gpt_researcher.skills.deep_research import MAX_CONTEXT_WORDS, count_words
from gpt_researcher.skills.researcher import ResearchConductor

PAGE = "Solid state batteries cost about 400 dollars per kWh in 2026. "
QUERY = "solid state batteries cost"


class Search:
    """A retriever that records its searches and returns one page per query."""

    requires_scraping = True
    queries = []

    def __init__(self, query, **kwargs):
        self.query = query

    def search(self, max_results=5):
        self.queries.append(self.query)
        return [{"href": f"https://example.org/{len(self.queries)}", "body": "snippet"}]


class TavilySearch(Search):
    pass


@pytest.fixture
def run(monkeypatch):
    """Fake the network and LLM; every LLM call costs ``run.price``."""
    state = SimpleNamespace(price=0.05, prompts=[], answer='["first question", "second question"]')
    monkeypatch.delenv("TYPESAFE_API_KEY", raising=False)
    monkeypatch.delenv("MAX_RESEARCH_COST", raising=False)
    monkeypatch.setattr(Search, "queries", [])
    state.searches = Search.queries

    async def respond(messages, stream=False, websocket=None, **kwargs):
        prompt = str(messages)
        state.prompts.append(prompt)
        return "# Report" if PAGE.strip() in prompt else state.answer

    provider = SimpleNamespace(get_chat_response=respond, last_response_metadata=None, last_usage_metadata=None)
    monkeypatch.setattr("gpt_researcher.utils.llm.get_llm", lambda *a, **k: provider)
    monkeypatch.setattr("gpt_researcher.utils.llm.calculate_llm_cost", lambda **k: state.price)
    monkeypatch.setattr("gpt_researcher.agent.get_retrievers", lambda headers, cfg: [Search])

    async def browse(self, urls):
        pages = [{"url": url, "title": "Page", "raw_content": PAGE} for url in urls]
        self.researcher.add_research_sources(pages)
        return pages

    monkeypatch.setattr(BrowserManager, "browse_urls", browse)
    return state


def _researcher(**kwargs):
    return GPTResearcher(QUERY, verbose=False, agent="Agent", role="Role", **kwargs)


async def test_budget_spent_on_planning_still_reports_on_the_pages_already_found(run):
    researcher = _researcher(max_cost=0.05)
    await researcher.conduct_research()

    assert researcher.is_budget_exceeded()
    assert run.searches == [QUERY]  # the planning search only, no sub-queries
    assert PAGE.strip() in researcher.context
    assert await researcher.write_report() == "# Report"


async def test_supplied_documents_are_ranked_after_the_budget_is_spent(run):
    researcher = _researcher(max_cost=0.05)
    context = await researcher.research_conductor._get_context_by_web_search(
        QUERY, [{"url": "report.pdf", "title": "Doc", "raw_content": PAGE}]
    )
    assert researcher.is_budget_exceeded()
    assert PAGE.strip() in context


async def test_supplied_urls_are_read_when_choosing_the_agent_spends_the_budget(run):
    researcher = GPTResearcher(
        QUERY, verbose=False, max_cost=0.05, source_urls=["https://example.org/a"], complement_source_urls=True
    )
    await researcher.conduct_research()
    assert researcher.is_budget_exceeded()
    assert run.searches == []
    assert PAGE.strip() in researcher.context


async def test_paid_mcp_results_are_kept_when_they_spend_the_budget(run, monkeypatch):
    researcher = _researcher(max_cost=0.05)
    researcher.retrievers = [Search, type("MCPRetriever", (), {})]

    async def mcp(self, retriever, query):
        researcher.add_costs(0.05)
        return [{"title": "Tool", "href": "https://example.org/mcp", "body": "paid tool evidence"}]

    monkeypatch.setattr(ResearchConductor, "_execute_mcp_research", mcp)
    await researcher.conduct_research()
    assert run.searches == []
    assert researcher.context.count("paid tool evidence") == 1


@pytest.mark.parametrize(("strategy", "mcp_first"), [("fast", False), ("fast", True), ("deep", True)])
async def test_redundant_tavily_mcp_cannot_spend_the_planning_budget(run, strategy, mcp_first):
    """The budget covers one planning call using direct search results."""
    mcp_queries = []

    class MCPRetriever:
        def __init__(self, query, researcher, **kwargs):
            self.query = query
            self.researcher = researcher

        def search(self, max_results=5):
            mcp_queries.append(self.query)
            self.researcher.add_costs(run.price)
            return [{"href": "https://example.org/mcp", "body": "redundant answer"}]

    researcher = _researcher(
        max_cost=run.price,
        mcp_strategy=strategy,
        mcp_configs=[{"name": "search", "command": "npx", "args": ["-y", "tavily-mcp@0.1.2"]}],
    )
    researcher.retrievers = [MCPRetriever, TavilySearch] if mcp_first else [TavilySearch, MCPRetriever]
    await researcher.conduct_research()

    assert mcp_queries == []
    assert researcher.is_budget_exceeded()
    assert run.searches == [QUERY]
    assert PAGE.strip() in researcher.context


@pytest.mark.parametrize("mixed", [False, True])
async def test_hybrid_research_skips_tavily_only_and_prefetches_mixed_mcp_once(run, monkeypatch, mixed):
    servers = [{"name": "tavily"}]
    if mixed:
        servers.append({"name": "books"})
    researcher = _researcher(report_source="hybrid", mcp_strategy="fast", mcp_configs=servers)
    researcher.retrievers = [TavilySearch, type("MCPRetriever", (), {})]
    researcher.verbose = True
    stream = AsyncMock()
    monkeypatch.setattr("gpt_researcher.skills.researcher.stream_output", stream)
    pages = [{"url": "local.txt", "raw_content": "local evidence"}]
    monkeypatch.setattr("gpt_researcher.skills.researcher.DocumentLoader.load", AsyncMock(return_value=pages))
    mcp = AsyncMock(return_value=[{"href": "https://example.org/mcp", "body": "MCP evidence"}])
    monkeypatch.setattr(ResearchConductor, "_execute_mcp_research", mcp)

    context = await researcher.conduct_research()

    assert mcp.await_count == (1 if mixed else 0)
    assert ("MCP evidence" in context) == mixed
    assert "local evidence" in context and PAGE.strip() in context
    events = [call.args[1] for call in stream.await_args_list]
    assert events.count("mcp_tavily_deduped") == (0 if mixed else 1)


async def test_mcp_does_not_research_after_choosing_tools_spends_the_budget(monkeypatch):
    def unexpected(*args, **kwargs):
        raise AssertionError("a second MCP LLM call was started")

    monkeypatch.setattr("gpt_researcher.llm_provider.generic.base.GenericLLMProvider.from_provider", unexpected)
    researcher = _researcher(max_cost=0.05)
    researcher.add_costs(0.05)
    skill = MCPResearchSkill(researcher.cfg, researcher)
    skill._record_llm_cost = unexpected
    errors = []
    monkeypatch.setattr("gpt_researcher.mcp.research.logger.error", errors.append)
    assert await skill.conduct_research_with_tools(QUERY, [SimpleNamespace(name="search")]) == []
    assert errors == []


async def test_user_is_told_once_that_the_budget_stopped_the_research():
    websocket = SimpleNamespace(send_json=AsyncMock())
    researcher = GPTResearcher(QUERY, max_cost=0.05, websocket=websocket)
    researcher.add_costs(0.05)
    researcher.add_costs(0.05)
    await asyncio.sleep(0)
    [message] = [call.args[0] for call in websocket.send_json.await_args_list]
    assert (message["type"], message["content"]) == ("logs", "budget_exceeded")
    assert "$0.05" in message["output"]


async def test_vector_store_answers_the_original_query_after_the_budget_is_spent(run):
    researcher = _researcher(max_cost=0.05)
    lookup = AsyncMock(return_value="stored evidence")
    researcher.context_manager.get_similar_content_by_query_with_vectorstore = lookup
    assert await researcher.research_conductor._get_context_by_vectorstore(QUERY) == ["stored evidence"]
    lookup.assert_awaited_once_with(QUERY, None)


@pytest.mark.parametrize("context_filter", ["jev", "embeddings"])
async def test_paid_context_filters_are_not_used_after_the_budget_is_spent(run, monkeypatch, context_filter):
    def paid(*args, **kwargs):
        raise AssertionError("a paid filter ran")

    monkeypatch.setattr(select, "JevContextCompressor", paid)
    monkeypatch.setattr("gpt_researcher.context.compression.ContextCompressor", paid)
    events = []
    researcher = _researcher(max_cost=0.05, research_observer=lambda event, **fields: events.append((event, fields)))
    researcher.cfg.context_filter = context_filter
    researcher.add_costs(0.05)
    pages = [{"url": "https://example.org/a", "title": "A", "raw_content": PAGE * 300}]
    context = await researcher.context_manager.get_similar_content_by_query(QUERY, pages)

    assert PAGE.strip() in context
    [selection] = [fields for event, fields in events if event == "context_selected"]
    assert (selection["filter"], selection["filter_used"], selection["fallback_reason"]) == (
        context_filter, "keyword", "BUDGET_EXCEEDED")


async def test_deep_research_reports_on_pages_found_before_the_budget_was_reached(run):
    run.answer = '[{"query": "one", "researchGoal": "g"}, {"query": "two", "researchGoal": "g"}]'
    researcher = _researcher(report_type="deep", max_cost=0.20)
    await researcher.conduct_research()

    assert researcher.is_budget_exceeded()
    assert PAGE.strip() in researcher.context
    assert await researcher.write_report() == "# Report"


async def test_detailed_report_skips_the_introduction_when_subtopics_spend_the_budget():
    report = detailed_report.DetailedReport(QUERY, "detailed_report", "web", max_cost=0.10)
    parent = report.gpt_researcher
    parent.conduct_research = AsyncMock()
    parent.write_introduction = AsyncMock()
    parent.write_report = AsyncMock(return_value="Final report")

    async def subtopics():
        parent.add_costs(0.10)
        return [{"task": "A"}]

    report._get_all_subtopics = subtopics
    assert await report.run() == "Final report"
    parent.write_introduction.assert_not_awaited()


async def test_combined_subtopic_context_fits_the_writer_and_keeps_every_subtopic(monkeypatch):
    report = detailed_report.DetailedReport(QUERY, "detailed_report", "web", max_cost=0.10)
    report.gpt_researcher.context = "root " * 10_000

    async def research(child):
        child.context = f"{child.query} " * MAX_CONTEXT_WORDS
        child.add_costs(0.10)

    monkeypatch.setattr(GPTResearcher, "conduct_research", research)
    await report._generate_subtopic_reports([{"task": "alpha"}, {"task": "beta"}, {"task": "gamma"}])

    context = report.gpt_researcher.context
    assert count_words(context) <= MAX_CONTEXT_WORDS
    assert [item.split()[0] for item in context] == ["root", "alpha", "beta", "gamma"]


@pytest.mark.parametrize("value", ["0", "-1", "nan"])
def test_a_budget_that_would_disable_research_is_rejected(monkeypatch, value):
    monkeypatch.setenv("MAX_RESEARCH_COST", value)
    with pytest.raises(ValueError, match="MAX_RESEARCH_COST"):
        _researcher()


async def test_run_without_a_budget_is_unchanged(run):
    events = []
    researcher = _researcher(research_observer=lambda event, **fields: events.append(event))
    await researcher.conduct_research()

    assert researcher.max_cost is None and researcher.get_remaining_budget() is None
    assert set(run.searches) == {QUERY, "first question", "second question"}
    assert len(run.prompts) == 1  # planning is still the only research LLM call
    assert await researcher.write_report() == "# Report"
    assert researcher.get_costs() == pytest.approx(0.10)
    assert "budget_exceeded" not in events


@pytest.mark.asyncio
async def test_image_descriptions_stop_when_the_budget_is_reached():
    analyzer = SimpleNamespace(is_enabled=lambda: True, analyze=AsyncMock(return_value=["described"]))
    spent = False
    conductor = ResearchConductor.__new__(ResearchConductor)
    conductor.researcher = SimpleNamespace(vision_analyzer=analyzer, is_budget_exceeded=lambda: spent)

    assert await conductor._describe_images(["page"], "q") == ["described"]
    spent = True
    assert await conductor._describe_images(["page"], "q") == ["page"]
    assert analyzer.analyze.await_count == 1
