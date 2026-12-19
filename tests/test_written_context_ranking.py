from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest

from gpt_researcher.skills.context_manager import ContextManager


@pytest.mark.asyncio
@pytest.mark.parametrize("first", [["best", "next"], ["next", "best"]])
@pytest.mark.parametrize("max_results", [1, 3, 10])
async def test_written_context_keeps_retrieval_rank(first, max_results):
    manager = ContextManager(SimpleNamespace(kwargs={}))
    retrieve = AsyncMock(side_effect=[first, ["next", "shared", "last"]])
    manager._ContextManager__get_similar_written_contents_by_query = retrieve

    result = await manager.get_similar_written_contents_by_draft_section_titles(
        "current section", ["draft section"], [], max_results=max_results
    )

    assert result == [*first, "shared", "last"][:max_results]


@pytest.mark.asyncio
async def test_written_context_with_no_matches():
    manager = ContextManager(SimpleNamespace(kwargs={}))
    manager._ContextManager__get_similar_written_contents_by_query = AsyncMock(
        return_value=[]
    )

    assert await manager.get_similar_written_contents_by_draft_section_titles(
        "current section", [], []
    ) == []


@pytest.mark.asyncio
async def test_small_limit_still_leaves_room_for_duplicates():
    memory = Mock()
    memory.get_embeddings.side_effect = ValueError("No embeddings configured")
    manager = ContextManager(SimpleNamespace(kwargs={}, verbose=False, memory=memory))
    first = {"section_title": "First", "written_content": "battery cost"}
    second = {"section_title": "Second", "written_content": "battery cost"}
    results = await manager.get_similar_written_contents_by_draft_section_titles(
        "battery cost", [], [first, first, second], max_results=2
    )
    assert len(results) == 2
    assert "First" in results[0] and "Second" in results[1]


@pytest.mark.asyncio
@pytest.mark.parametrize("limit", [0, -1])
async def test_non_positive_limit_skips_ranking(limit):
    manager = ContextManager(SimpleNamespace(kwargs={}))
    retrieve = AsyncMock(return_value=["first", "second"])
    manager._ContextManager__get_similar_written_contents_by_query = retrieve
    assert await manager.get_similar_written_contents_by_draft_section_titles(
        "current", ["draft"], [], max_results=limit
    ) == []
    retrieve.assert_not_awaited()
