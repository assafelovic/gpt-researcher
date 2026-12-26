"""Exercise real section splitting, concurrent title retrieval and report writes."""
import threading
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from langchain_core.embeddings import Embeddings

from backend.report_type import DetailedReport
from gpt_researcher import GPTResearcher
from gpt_researcher.context.compression import WrittenContentCompressor, WrittenSectionCache
from gpt_researcher.skills.context_manager import ContextManager


class CountingEmbeddings(Embeddings):
    def __init__(self):
        self.batches = []
        self.queries = []

    def embed_documents(self, texts):
        self.batches.append(list(texts))
        return [[1.0, 0.0] if "wind" in text else [0.0, 1.0] for text in texts]

    def embed_query(self, text):
        self.queries.append(text)
        return [1.0, 0.0] if "wind" in text else [0.0, 1.0]


@pytest.mark.parametrize("change_model", [False, True])
async def test_detailed_report_only_embeds_new_chunks(monkeypatch, change_model):
    embeddings = CountingEmbeddings()
    monkeypatch.setattr(GPTResearcher, "memory", SimpleNamespace(get_embeddings=lambda: embeddings))

    async def research(self):
        if change_model and self.query == "three":
            self.cfg.embedding_model = "another-model"

    monkeypatch.setattr(GPTResearcher, "conduct_research", research)
    monkeypatch.setattr(GPTResearcher, "get_draft_section_titles", AsyncMock(return_value=["## solar", "## wind"]))
    write = AsyncMock(side_effect=["## A\n\nwind turbines", "## B\n\nsolar panels", "## C\n\nmore"])
    monkeypatch.setattr(GPTResearcher, "write_report", write)
    report = DetailedReport("energy", "detailed_report", "web")
    await report._generate_subtopic_reports([{"task": name} for name in ("one", "two", "three")])

    matches = write.await_args_list[2].kwargs["relevant_written_contents"]
    assert any("wind turbines" in match for match in matches)
    assert any("solar panels" in match for match in matches)
    expected = ["wind turbines", "solar panels"] if change_model else ["solar panels"]
    assert embeddings.batches == [["wind turbines"], expected]
    assert embeddings.queries.count("solar") >= 2
    assert embeddings.queries.count("wind") >= 2


async def test_shared_chunks_keep_distinct_titles_and_charge_once():
    embeddings = CountingEmbeddings()
    charges = []
    researcher = SimpleNamespace(
        memory=SimpleNamespace(get_embeddings=lambda: embeddings),
        kwargs={}, verbose=False, add_costs=charges.append,
    )
    sections = [{"section_title": title, "written_content": "wind"} for title in ("A", "B")]
    results = await ContextManager(researcher).get_similar_written_contents_by_draft_section_titles(
        "wind", ["wind farm", "wind speed"], sections,
    )
    assert set(results) == {"Title: A\nContent: wind\n", "Title: B\nContent: wind\n"}
    assert embeddings.batches == [["wind"]]
    assert sorted(embeddings.queries) == ["wind", "wind farm", "wind speed"]
    assert len(charges) == 1 and charges[0] > 0


@pytest.mark.parametrize("bad_batch", [[[1.0, 0.0]], [[1.0, 0.0], []]])
async def test_bad_batch_is_retried_in_full(monkeypatch, bad_batch):
    embeddings = CountingEmbeddings()
    sections = [{"written_content": text} for text in ("wind", "solar")]
    compressor = WrittenContentCompressor(sections, embeddings, 0.5, section_cache=WrittenSectionCache())
    with monkeypatch.context() as patch:
        patch.setattr(embeddings, "embed_documents", lambda texts: bad_batch)
        with pytest.raises(ValueError):
            await compressor.async_get_context("wind")
    assert await compressor.async_get_context("solar") == ["Title: \nContent: solar\n"]
    assert embeddings.batches == [["wind", "solar"]]


async def test_timed_out_fill_does_not_block_retry(monkeypatch):
    embeddings = CountingEmbeddings()
    cache = WrittenSectionCache()
    compressor = WrittenContentCompressor([{"written_content": "wind"}], embeddings, 0.5, section_cache=cache)
    release = threading.Event()

    def stalled(texts):
        release.wait(5)
        return [[0.0, 1.0]]

    try:
        with monkeypatch.context() as patch:
            patch.setenv("EMBEDDING_TIMEOUT", "0.1")
            patch.setattr(embeddings, "embed_documents", stalled)
            with pytest.raises(TimeoutError, match="EMBEDDING_TIMEOUT"):
                await compressor.async_get_context("wind")
        assert await compressor.async_get_context("wind") == ["Title: \nContent: wind\n"]
    finally:
        release.set()
