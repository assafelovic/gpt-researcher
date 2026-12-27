"""Invalid Jev concurrency must fall back rather than hang context selection."""

import asyncio
from types import SimpleNamespace

import httpx
import pytest

from gpt_researcher.context.jev_filter import JevClient
from gpt_researcher.context.select import select_context


@pytest.mark.parametrize("limit", ["0", "-1", "invalid", "1.5", ""])
async def test_invalid_concurrency_falls_back_without_a_request(monkeypatch, limit):
    monkeypatch.setenv("JEV_CONCURRENCY", limit)
    monkeypatch.setenv("TYPESAFE_API_KEY", "test-key")
    monkeypatch.setenv("COMPRESSION_THRESHOLD", "0")
    requests = []

    def respond(request):
        requests.append(request)
        return httpx.Response(200, json={"answers": {"usefulness": {"score": 3}}})

    monkeypatch.setattr(
        JevClient, "session", lambda self: httpx.AsyncClient(transport=httpx.MockTransport(respond))
    )
    selected = []
    context = await asyncio.wait_for(
        select_context(
            "battery", [{"url": "https://example.test", "raw_content": "battery evidence"}],
            SimpleNamespace(context_filter="jev"), on_selected=selected.append,
        ), timeout=1,
    )
    assert "battery evidence" in context
    assert selected[0]["filter_used"] == "keyword"
    assert selected[0]["fallback_reason"] == "JevError"
    assert not requests


@pytest.mark.parametrize("limit", ["1", "2"])
async def test_positive_concurrency_still_limits_scoring_requests(monkeypatch, limit):
    monkeypatch.setenv("JEV_CONCURRENCY", limit)
    active = peak = calls = 0

    async def respond(request):
        nonlocal active, peak, calls
        active += 1
        calls += 1
        peak = max(peak, active)
        await asyncio.sleep(0)
        active -= 1
        return httpx.Response(200, json={"answers": {"usefulness": {"score": 2.5}}})

    client = JevClient(api_key="test-key")
    async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as http:
        scores = await asyncio.gather(*(
            client.score_relevance(http, "battery", "evidence") for _ in range(4)
        ))
    assert scores == [2.5] * 4
    assert calls == 4
    assert peak == int(limit)
