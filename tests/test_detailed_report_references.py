"""DetailedReport References must list only sources whose content was retrieved.

``visited_urls`` is the deduplication set: a URL is added before its fetch
is attempted, so a page that fails (e.g. HTTP 503) stays in it. Building the
bibliography from that set cites pages that contributed nothing.
"""

from types import SimpleNamespace

import pytest

from backend.report_type import DetailedReport
from backend.report_type.detailed_report import detailed_report as detailed_module
from gpt_researcher.actions.markdown_processing import add_references

ROOT = "https://example.test/root"
CHILD = "https://example.test/child"
PREFETCHED = "https://example.test/prefetched"


class _FakeResearcher:
    """Stands in for GPTResearcher; ``scenario`` maps query -> (url, retrieved)."""

    scenario = {}

    def __init__(self, query=None, visited_urls=None, **_kwargs):
        self.query = query
        self.visited_urls = visited_urls if visited_urls is not None else set()
        self.agent = "agent"
        self.role = "role"
        self.mcp_configs = None
        self.mcp_strategy = None
        self.cfg = SimpleNamespace(
            max_search_results_per_query=5,
            embedding_provider="openai", embedding_model="m", embedding_kwargs={},
        )
        self.context_manager = SimpleNamespace()
        self._sources = []

    async def conduct_research(self):
        url, retrieved = self.scenario[self.query]
        # Attempted URLs join visited_urls whether or not the fetch worked;
        # only retrieved content lands in research_sources. Prefetched
        # retriever results are stored as a bare {"url": ...} dict.
        self.visited_urls.add(url)
        if retrieved:
            self._sources.append({"url": url, "raw_content": "page text"})
        if self.query != "Topic":
            self._sources.append({"url": PREFETCHED})

    def get_research_sources(self):
        return self._sources

    def add_research_sources(self, sources):
        self._sources.extend(sources)

    async def get_subtopics(self):
        return SimpleNamespace(subtopics=[SimpleNamespace(task="Child")])

    async def write_introduction(self):
        return "Introduction"

    async def get_draft_section_titles(self, _query):
        return "## Findings"

    def extract_headers(self, _text):
        return []

    async def get_similar_written_contents_by_draft_section_titles(self, *_args):
        return []

    async def write_report(self, **_kwargs):
        return "## Findings\n\nSection content."

    def add_costs(self, _costs):
        pass

    def get_costs(self):
        return 0

    def extract_sections(self, _text):
        return []

    def table_of_contents(self, _text):
        return ""

    async def write_report_conclusion(self, _text):
        return "Conclusion"

    def add_references(self, report_markdown, urls):
        return add_references(report_markdown, urls)


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("root_retrieved", "child_retrieved"),
    [(False, False), (False, True), (True, False), (True, True)],
)
async def test_references_exclude_failed_fetches(
    monkeypatch, root_retrieved, child_retrieved
):
    _FakeResearcher.scenario = {
        "Topic": (ROOT, root_retrieved),
        "Child": (CHILD, child_retrieved),
    }
    monkeypatch.setattr(detailed_module, "GPTResearcher", _FakeResearcher)

    report = await DetailedReport("Topic", "detailed_report", "web").run()

    references = report.partition("## References")[2]
    assert (ROOT in references) is root_retrieved
    assert (CHILD in references) is child_retrieved
    # Prefetched content was retrieved too, despite having no raw_content.
    assert PREFETCHED in references
