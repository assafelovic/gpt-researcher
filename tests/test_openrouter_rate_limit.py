"""OPENROUTER_LIMIT_RPS limits the whole process, not each completion on its own."""

from types import SimpleNamespace

import pytest
from langchain_core import rate_limiters

from gpt_researcher.llm_provider.generic.base import GenericLLMProvider


@pytest.fixture
def clock(monkeypatch):
    now = SimpleNamespace(seconds=0.0)
    monkeypatch.setattr(rate_limiters, "time", SimpleNamespace(monotonic=lambda: now.seconds))
    monkeypatch.setenv("OPENROUTER_API_KEY", "test-key")
    return now


def _limiters(count):
    # create_chat_completion builds a provider per call, as this does.
    return [
        GenericLLMProvider.from_provider("openrouter", model="google/gemini-2.0-flash-001").llm.rate_limiter
        for _ in range(count)
    ]


def _allowed(limiters):
    return sum(limiter.acquire(blocking=False) for limiter in limiters)


# Rates no other test uses, so that each case starts with a new limiter.
@pytest.mark.parametrize(("rps", "allowed"), [("1.25", 1), ("3.25", 3)])
def test_concurrent_completions_share_the_limit(clock, monkeypatch, rps, allowed):
    monkeypatch.setenv("OPENROUTER_LIMIT_RPS", rps)
    limiters = _limiters(6)
    assert _allowed(limiters) == 0  # The first call only starts the clock.

    clock.seconds = 1.0
    assert _allowed(limiters) == allowed


def test_a_changed_limit_takes_effect(clock, monkeypatch):
    monkeypatch.setenv("OPENROUTER_LIMIT_RPS", "1.75")
    [slow] = _limiters(1)
    monkeypatch.setenv("OPENROUTER_LIMIT_RPS", "2.75")
    [fast] = _limiters(1)

    assert (slow.requests_per_second, fast.requests_per_second) == (1.75, 2.75)
