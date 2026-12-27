"""Planning sources must reach retrieval even if later searches return nothing."""
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from gpt_researcher.skills.researcher import ResearchConductor


class PlanningSourcesTests(unittest.IsolatedAsyncioTestCase):
    def make_conductor(self, *, full_content=False, report_type="research_report"):
        calls = []

        class Retriever:
            requires_scraping = not full_content

            def __init__(self, query, query_domains=None):
                self.query = query

            def search(self, max_results=5):
                calls.append(self.query)
                if len(calls) == 1:
                    result = {"href": "https://example.org/award", "body": "Preview only"}
                    if full_content:
                        result["raw_content"] = "Verified award winner: Example."
                    return [result, dict(result)]
                return []

        async def browse(urls):
            return [{"url": url, "raw_content": "Verified award winner: Example."} for url in urls]

        async def compress(query, data):
            return " ".join(item["raw_content"] for item in data)

        researcher = SimpleNamespace(
            retrievers=[Retriever], cfg=SimpleNamespace(max_search_results_per_query=5),
            verbose=False, websocket=None, visited_urls=set(), role="Researcher",
            parent_query="", report_type=report_type, kwargs={}, add_costs=lambda *a: None,
            add_research_sources=lambda *a: None, vector_store=None,
            scraper_manager=SimpleNamespace(browse_urls=AsyncMock(side_effect=browse)),
            context_manager=SimpleNamespace(get_similar_content_by_query=AsyncMock(side_effect=compress)),
        )
        return ResearchConductor(researcher), calls

    async def run_research(self, conductor, **kwargs):
        with patch("gpt_researcher.skills.researcher.plan_research_outline",
                   AsyncMock(return_value=["targeted follow-up"])), \
             patch("gpt_researcher.skills.researcher.stream_output", AsyncMock()):
            return await conductor._get_context_by_web_search("original question", **kwargs)

    async def test_planning_url_survives_empty_followup_searches(self):
        conductor, calls = self.make_conductor()
        context = await self.run_research(conductor)
        self.assertIn("Verified award winner: Example.", context)
        self.assertNotIn("Preview only", context)
        fetched = [url for call in conductor.researcher.scraper_manager.browse_urls.call_args_list
                   for url in call.args[0]]
        self.assertEqual(fetched.count("https://example.org/award"), 1)
        self.assertIn("targeted follow-up", calls)

    async def test_subtopic_preserves_planning_source_without_researching_original_query(self):
        conductor, calls = self.make_conductor(report_type="subtopic_report")
        context = await self.run_research(conductor)
        self.assertIn("Verified award winner: Example.", context)
        self.assertEqual(calls.count("original question"), 1)

    async def test_full_content_is_preserved_without_fetching_url(self):
        conductor, _ = self.make_conductor(full_content=True)
        context = await self.run_research(conductor)
        self.assertEqual(context.count("Verified award winner: Example."), 1)
        fetched = [url for call in conductor.researcher.scraper_manager.browse_urls.call_args_list
                   for url in call.args[0]]
        self.assertEqual(fetched, [])

    async def test_provided_documents_do_not_trigger_web_scraping(self):
        conductor, _ = self.make_conductor()
        context = await self.run_research(conductor, scraped_data=[
            {"url": "local", "raw_content": "Provided document."}])
        self.assertIn("Provided document.", context)
        conductor.researcher.scraper_manager.browse_urls.assert_not_awaited()

    async def test_failed_initial_page_does_not_abort_followups(self):
        conductor, calls = self.make_conductor()
        conductor.researcher.scraper_manager.browse_urls.side_effect = RuntimeError("Page unavailable")
        await self.run_research(conductor)
        self.assertIn("targeted follow-up", calls)

    async def test_empty_initial_results_still_allow_followup_context(self):
        conductor, _ = self.make_conductor()
        with patch.object(conductor, "_get_initial_search_results", AsyncMock(return_value=[])):
            context = await self.run_research(conductor)
        self.assertIn("Verified award winner: Example.", context)

    async def test_initial_results_do_not_replace_other_retrievers(self):
        conductor, _ = self.make_conductor()

        class OtherRetriever:
            requires_scraping = True

            def __init__(self, query, query_domains=None):
                pass

            def search(self, max_results=5):
                return [{"href": "https://example.org/other", "body": "Other preview"}]

        conductor.researcher.retrievers.append(OtherRetriever)
        await self.run_research(conductor)
        fetched = [url for call in conductor.researcher.scraper_manager.browse_urls.call_args_list
                   for url in call.args[0]]
        self.assertCountEqual(fetched, ["https://example.org/award", "https://example.org/other"])

    async def test_mcp_planning_results_are_not_scraped(self):
        conductor, _ = self.make_conductor()
        conductor.researcher.retrievers[0].__name__ = "MCPRetriever"
        context = await conductor._get_context_from_initial_results(
            "question", [], [{"href": "https://example.org/mcp"}])
        self.assertEqual(context, "")
        conductor.researcher.scraper_manager.browse_urls.assert_not_awaited()

    async def test_disabled_mcp_is_skipped_during_planning(self):
        mcp_queries = []

        class MCPRetriever:
            def __init__(self, query, query_domains=None, researcher=None):
                self.query = query

            def search(self, max_results=5):
                mcp_queries.append(self.query)
                return []

        for use_web_retriever in (True, False):
            with self.subTest(use_web_retriever=use_web_retriever):
                mcp_queries.clear()
                conductor, web_queries = self.make_conductor(report_type="subtopic_report")
                web_retrievers = conductor.researcher.retrievers if use_web_retriever else []
                conductor.researcher.retrievers = [MCPRetriever, *web_retrievers]
                conductor.researcher.mcp_strategy = "disabled"

                context = await self.run_research(conductor)

                self.assertEqual(mcp_queries, [])
                if use_web_retriever:
                    self.assertEqual(web_queries, ["original question", "targeted follow-up"])
                    self.assertIn("Verified award winner: Example.", context)
                else:
                    self.assertEqual(context, [])

    def make_mcp_first_conductor(self, hits, *, strategy="fast", mcp_only=False):
        queries = []

        class MCPRetriever:
            def __init__(self, query, **kwargs):
                self.query = query

            def search(self, max_results=5):
                queries.append(self.query)
                return hits

        conductor, web_queries = self.make_conductor()
        researcher = conductor.researcher
        researcher.retrievers = [MCPRetriever] if mcp_only else [MCPRetriever, *researcher.retrievers]
        researcher.mcp_strategy = strategy
        researcher.headers = {}
        researcher.query_domains = []
        return conductor, queries, web_queries

    async def test_mcp_only_searches_the_original_question_once(self):
        hits = [{"title": "Book", "href": "https://example.org/book", "body": "Book evidence"}]
        for strategy in ("fast", "deep"):
            with self.subTest(strategy=strategy):
                conductor, queries, _ = self.make_mcp_first_conductor(hits, strategy=strategy, mcp_only=True)
                context = await conductor._get_context_by_web_search("original question")
                self.assertEqual(queries, ["original question"])
                self.assertEqual(context.count("Book evidence"), 1)

    async def test_duplicate_mcp_entries_share_one_original_search(self):
        hits = [{"body": "Book evidence"}]
        conductor, queries, _ = self.make_mcp_first_conductor(hits, mcp_only=True)
        configured = conductor.researcher.retrievers
        configured.append(configured[0])

        context = await conductor._get_context_by_web_search("original question")

        self.assertEqual(queries, ["original question"])
        self.assertEqual(context.count("Book evidence"), 1)
        self.assertEqual(len(conductor.researcher.retrievers), 2)

    async def test_fast_mcp_prefetch_is_shared_only_within_one_run(self):
        hits = [{"body": "First answer"}]
        conductor, queries, _ = self.make_mcp_first_conductor(hits, mcp_only=True)
        researcher = conductor.researcher
        researcher.agent = "Agent"
        researcher.query = "original question"
        researcher.source_urls = []
        researcher.report_source = "web"
        researcher.cfg.curate_sources = False
        self.assertIn("First answer", await conductor.conduct_research())
        hits[0] = {"body": "Updated answer"}
        self.assertIn("Updated answer", await conductor.conduct_research())
        self.assertEqual(queries, ["original question", "original question"])

    async def test_fast_mcp_first_reuses_the_tool_answer_for_planning(self):
        hit = {"title": "Book", "href": "https://example.org/book", "body": "Book evidence"}
        link = {"title": "Catalogue", "href": "https://example.org/index", "body": ""}
        for hits in ([hit, link], []):
            with self.subTest(hits=hits):
                conductor, queries, web_queries = self.make_mcp_first_conductor(hits)
                planner = AsyncMock(return_value=["follow-up"])
                with patch("gpt_researcher.skills.researcher.plan_research_outline", planner):
                    context = await conductor._get_context_by_web_search("original question")
                self.assertEqual(queries, ["original question"])
                self.assertEqual(planner.await_args.kwargs["search_results"], hits)
                self.assertIn("follow-up", web_queries)
                self.assertIn("Verified award winner: Example.", context)
                self.assertEqual("Book evidence" in context, bool(hits))


if __name__ == "__main__":
    unittest.main()
