"""A falsy-but-valid cost callback must still receive embedding costs (#2530)."""

from unittest.mock import AsyncMock

import pytest
from langchain_core.embeddings import DeterministicFakeEmbedding

from gpt_researcher.context.compression import ContextCompressor, WrittenContentCompressor
from gpt_researcher.context.jev_filter import JevClient, JevContextCompressor


class CostLedger(list):
    """Callable cost accumulator that is falsy while it is still empty."""

    __call__ = list.append


def _ledger():
    ledger = CostLedger()
    assert callable(ledger)
    assert not ledger
    return ledger


@pytest.mark.asyncio
async def test_context_compressor_calls_falsy_cost_callback(monkeypatch):
    monkeypatch.setenv("COMPRESSION_THRESHOLD", "1")
    ledger = _ledger()
    compressor = ContextCompressor(
        documents=[{"url": "https://example.org/1", "title": "t", "raw_content": "evidence " * 100}],
        embeddings=DeterministicFakeEmbedding(size=4),
        similarity_threshold=0.0,
        max_results=1,
    )
    await compressor.async_get_context("evidence", cost_callback=ledger)
    assert len(ledger) == 1
    assert ledger[0] >= 0


@pytest.mark.asyncio
async def test_written_content_compressor_calls_falsy_cost_callback():
    ledger = _ledger()
    compressor = WrittenContentCompressor(
        documents=[{"section_title": "S", "written_content": "evidence " * 100}],
        embeddings=DeterministicFakeEmbedding(size=4),
        similarity_threshold=0.0,
    )
    await compressor.async_get_context("evidence", cost_callback=ledger)
    assert len(ledger) == 1
    assert ledger[0] >= 0


@pytest.mark.asyncio
async def test_jev_compressor_calls_falsy_cost_callback(monkeypatch):
    monkeypatch.setenv("COMPRESSION_THRESHOLD", "1")
    ledger = _ledger()
    client = JevClient(api_key="test")
    client.input_tokens = 1_000_000
    compressor = JevContextCompressor(
        [{"url": "a", "title": "a", "raw_content": "evidence " * 100}],
        client=client,
    )
    monkeypatch.setattr(compressor, "rank", AsyncMock(return_value=[]))
    await compressor.async_get_context("evidence", cost_callback=ledger)
    assert ledger == [client.cost]


@pytest.mark.asyncio
async def test_no_cost_callback_still_works(monkeypatch):
    monkeypatch.setenv("COMPRESSION_THRESHOLD", "1")
    compressor = ContextCompressor(
        documents=[{"url": "https://example.org/1", "title": "t", "raw_content": "evidence " * 100}],
        embeddings=DeterministicFakeEmbedding(size=4),
        similarity_threshold=0.0,
        max_results=1,
    )
    assert await compressor.async_get_context("evidence") is not None
