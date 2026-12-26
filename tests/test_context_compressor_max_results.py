"""Result limits for direct ContextCompressor calls."""

import pytest
from langchain_core.embeddings import DeterministicFakeEmbedding

from gpt_researcher.context import retriever
from gpt_researcher.context.compression import ContextCompressor


def _compressor(limit, contents=("evidence",) * 6):
    pages = [{"url": f"https://example.org/{i}", "raw_content": text} for i, text in enumerate(contents)]
    return ContextCompressor(
        documents=pages,
        embeddings=DeterministicFakeEmbedding(size=4),
        similarity_threshold=0.5,
        max_results=limit,
    )


@pytest.mark.asyncio
@pytest.mark.parametrize("threshold, limit", [("8000", 6), ("1", 2)])
async def test_configured_limit_is_used_without_an_override(monkeypatch, threshold, limit):
    monkeypatch.setenv("COMPRESSION_THRESHOLD", threshold)
    context = await _compressor(limit).async_get_context("evidence")
    assert context.count("Source: ") == limit


@pytest.mark.asyncio
@pytest.mark.parametrize("override", [0, 3])
async def test_explicit_limit_takes_precedence(override):
    context = await _compressor(1).async_get_context("evidence", max_results=override)
    assert context.count("Source: ") == override


@pytest.mark.asyncio
@pytest.mark.parametrize("limit", [1, 3], ids=["ranked", "direct"])
async def test_no_context_when_all_pages_are_blank(limit):
    compressor = _compressor(limit, [None, "", "  "])
    assert await compressor.async_get_context("evidence") == ""


@pytest.mark.asyncio
@pytest.mark.parametrize("limit", [1, 2], ids=["ranked", "direct"])
async def test_blank_pages_do_not_hide_relevant_content(limit):
    compressor = _compressor(limit, [None, "evidence"])
    context = await compressor.async_get_context("evidence")
    assert context.count("Source: ") == 1
    assert "Source: https://example.org/1" in context


@pytest.mark.asyncio
@pytest.mark.parametrize("padding, expected", [(511, 1), (512, 0)])
async def test_only_rank_content_within_the_page_limit(monkeypatch, padding, expected):
    monkeypatch.setattr(retriever, "_MAX_CONTENT_CHARS", 512)
    compressor = _compressor(1, [None, " " * padding + "x"])
    context = await compressor.async_get_context("x")
    assert context.count("Source: ") == expected


@pytest.mark.asyncio
async def test_embedding_filter_can_return_more_than_twenty_pages():
    compressor = _compressor(5, ["evidence"] * 30)
    context = await compressor.async_get_context("evidence", max_results=25)
    assert context.count("Source: ") == 25
