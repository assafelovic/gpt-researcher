"""An empty LangChain retrieval must not turn into a web search."""

from unittest.mock import AsyncMock, Mock

import pytest
from langchain_core.documents import Document

from gpt_researcher import GPTResearcher


def _researcher(documents):
    return GPTResearcher(
        query="What do my documents say?",
        report_source="langchain_documents",
        documents=documents,
        agent="Researcher",
        role="Researcher",
        verbose=False,
    )


@pytest.mark.parametrize(
    "documents",
    [[], [None, Document(page_content="")], [Document(page_content=" \t\n\u3000")]],
    ids=["empty", "filtered", "whitespace-only"],
)
async def test_no_usable_documents_leave_the_writer_without_sources(documents):
    researcher = _researcher(documents)
    researcher.vector_store = Mock()
    researcher.cfg.curate_sources = True
    researcher.source_curator.curate_sources = AsyncMock(return_value="invented source")
    search = AsyncMock(return_value="web result")
    researcher.research_conductor._get_context_by_web_search = search

    context = await researcher.conduct_research()

    search.assert_not_awaited()
    researcher.vector_store.load.assert_not_called()
    researcher.source_curator.curate_sources.assert_not_awaited()
    assert not context
    assert "no usable source material" in (await researcher.write_report()).lower()


async def test_usable_documents_still_reach_the_store_and_context():
    doc = Document(page_content="    local text\n", metadata={"source": "notes.txt"})
    researcher = _researcher([None, Document(page_content="\n"), doc])
    researcher.cfg.curate_sources = False
    researcher.vector_store = Mock()
    researcher.retrievers = []
    researcher.research_conductor.plan_research = AsyncMock(return_value=[])
    researcher.context_manager.get_similar_content_by_query = AsyncMock(
        side_effect=lambda query, data: data[0]["raw_content"]
    )

    assert await researcher.conduct_research() == "local text"
    researcher.vector_store.load.assert_called_once_with(
        [{"raw_content": "    local text\n", "url": "notes.txt"}]
    )
