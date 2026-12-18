"""Unit and regression tests for ContextSearch retriever."""

import importlib.util
import os
import pathlib
from unittest.mock import patch

import pytest

_CONTEXT_PATH = (
    pathlib.Path(__file__).resolve().parent.parent
    / "gpt_researcher"
    / "retrievers"
    / "context"
    / "context.py"
)
_spec = importlib.util.spec_from_file_location("_context_under_test", _CONTEXT_PATH)
_context_mod = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(_context_mod)
ContextSearch = _context_mod.ContextSearch


class _FakeResp:
    def __init__(self, payload, status_code=200):
        self.payload = payload
        self.status_code = status_code

    def raise_for_status(self):
        if self.status_code >= 400:
            raise _context_mod.requests.RequestException(f"HTTP {self.status_code}")

    def json(self):
        return self.payload


def test_missing_api_key_raises_clear_error():
    with patch.dict(os.environ, {}, clear=True), pytest.raises(Exception, match=r"CONTEXT_DEV_API_KEY"):
        ContextSearch("test query")


def test_api_key_lookup_supports_env_fallback_and_headers():
    with patch.dict(os.environ, {"CONTEXT_DEV_API_KEY": "ctxt-primary"}):
        assert ContextSearch("q").api_key == "ctxt-primary"
    with patch.dict(os.environ, {"CONTEXT_API_KEY": "ctxt-fallback"}, clear=True):
        assert ContextSearch("q").api_key == "ctxt-fallback"
    with patch.dict(os.environ, {}, clear=True):
        assert ContextSearch("q", headers={"context_dev_api_key": "ctxt-hdr"}).api_key == "ctxt-hdr"


@patch.dict(os.environ, {"CONTEXT_DEV_API_KEY": "test-context-key"})
def test_search_normalizes_results_and_sends_domains():
    payload = {
        "results": [
            {
                "title": "Context Docs",
                "url": "https://docs.context.dev/search/web",
                "description": "Search the web with Context.dev.",
            },
            {
                "title": "Stripe Webhooks",
                "url": "https://stripe.com/docs/webhooks",
                "highlights": ["Verify webhook signatures", "Handle retries"],
            },
        ],
        "next_cursor": None,
    }
    with patch.object(_context_mod.requests, "post", return_value=_FakeResp(payload)) as mock_post:
        results = ContextSearch(
            "webhook verification",
            query_domains=[" docs.context.dev ", "", "stripe.com"],
        ).search(max_results=5)

    assert results == [
        {
            "title": "Context Docs",
            "href": "https://docs.context.dev/search/web",
            "body": "Search the web with Context.dev.",
        },
        {
            "title": "Stripe Webhooks",
            "href": "https://stripe.com/docs/webhooks",
            "body": "Verify webhook signatures\nHandle retries",
        },
    ]
    call_kwargs = mock_post.call_args.kwargs
    assert call_kwargs["headers"]["Authorization"] == "Bearer test-context-key"
    assert call_kwargs["json"] == {
        "query": "webhook verification",
        "index": {"id": "web", "includeDomains": ["docs.context.dev", "stripe.com"]},
        "limit": 5,
    }


@patch.dict(os.environ, {"CONTEXT_DEV_API_KEY": "test-context-key"})
def test_news_topic_uses_news_index():
    with patch.object(_context_mod.requests, "post", return_value=_FakeResp({"results": []})) as mock_post:
        ContextSearch("latest ai news", topic="news").search(max_results=3)

    assert mock_post.call_args.kwargs["json"]["index"]["id"] == "news"


@patch.dict(os.environ, {"CONTEXT_DEV_API_KEY": "test-context-key"})
def test_search_handles_non_positive_max_results_and_malformed_items():
    assert ContextSearch("query").search(max_results=0) == []

    payload = {
        "results": [
            "not-a-dict",
            None,
            {"title": "Missing URL", "description": "skip"},
            {"url": "", "description": "skip"},
            {"url": "https://valid.example", "description": "ok"},
        ]
    }
    with patch.object(_context_mod.requests, "post", return_value=_FakeResp(payload)):
        results = ContextSearch("query").search(max_results=5)

    assert results == [{"href": "https://valid.example", "body": "ok"}]


@patch.dict(os.environ, {"CONTEXT_DEV_API_KEY": "test-context-key"})
def test_search_returns_empty_list_on_http_error():
    with patch.object(_context_mod.requests, "post", return_value=_FakeResp({}, status_code=500)):
        assert ContextSearch("query").search(max_results=5) == []
