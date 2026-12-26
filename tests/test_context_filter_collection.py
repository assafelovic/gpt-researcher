import asyncio
import json
from unittest.mock import AsyncMock, Mock

import pytest

from gpt_researcher.skills.context_manager import ContextManager


@pytest.fixture
def collector(monkeypatch):
    with monkeypatch.context() as scoped:
        scoped.setattr(ContextManager, "get_similar_content_by_query", ContextManager.get_similar_content_by_query)
        from evals.context_filter import collect
    return collect


@pytest.mark.parametrize("partial_run", ['{"id":', 'null', None])
def test_collect_replaces_incomplete_runs_and_reuses_complete_runs(tmp_path, monkeypatch, collector, partial_run):
    item = {"id": "example", "query": "find a source"}
    path = tmp_path / "example.json"
    if partial_run is not None:
        path.write_text(partial_run, encoding="utf-8")

    researcher = Mock(conduct_research=AsyncMock(), get_costs=Mock(return_value=0.0))
    constructor = Mock(return_value=researcher)
    monkeypatch.setattr(collector, "GPTResearcher", constructor)

    asyncio.run(collector.collect_one(item, tmp_path, asyncio.Semaphore(1)))
    first_run = path.read_bytes()
    saved = json.loads(first_run)
    assert saved.pop("research_seconds") >= 0.0
    assert saved == {
        **item,
        "research_cost": 0.0,
        "calls": [],
    }
    assert list(tmp_path.iterdir()) == [path]

    asyncio.run(collector.collect_one(item, tmp_path, asyncio.Semaphore(1)))
    constructor.assert_called_once_with(query=item["query"], report_type="research_report")
    researcher.conduct_research.assert_awaited_once()
    assert path.read_bytes() == first_run


def test_collect_does_not_publish_a_partially_serialized_run(tmp_path, monkeypatch, collector):
    researcher = Mock(conduct_research=AsyncMock(), get_costs=Mock(return_value=object()))
    monkeypatch.setattr(collector, "GPTResearcher", Mock(return_value=researcher))

    with pytest.raises(TypeError, match="not JSON serializable"):
        asyncio.run(collector.collect_one({"id": "example", "query": "query"}, tmp_path, asyncio.Semaphore(1)))

    assert list(tmp_path.iterdir()) == []
