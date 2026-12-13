"""Result limits for direct ContextCompressor calls."""

import pytest
from langchain_core.embeddings import DeterministicFakeEmbedding

from gpt_researcher.context.compression import ContextCompressor


def _compressor(limit):
    pages = [{"url": f"https://example.org/{i}", "raw_content": "evidence"} for i in range(6)]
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
