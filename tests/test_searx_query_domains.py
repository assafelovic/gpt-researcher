"""Regression tests for SearxSearch requests and result handling."""

import importlib.util
import json
import os
import pathlib
from unittest.mock import patch

import pytest

# Import the module directly to avoid loading heavy optional dependencies
_SEARX_PATH = (
    pathlib.Path(__file__).resolve().parent.parent
    / "gpt_researcher" / "retrievers" / "searx" / "searx.py"
)
_spec = importlib.util.spec_from_file_location("_searx_testmod", _SEARX_PATH)
_searx = importlib.util.module_from_spec(_spec)
with patch.dict(os.environ, {"SEARX_URL": "https://searx.example/"}, clear=False):
    _spec.loader.exec_module(_searx)
SearxSearch = _searx.SearxSearch


class _FakeResp:
    def __init__(self, payload):
        self._payload = payload

    def raise_for_status(self):
        return None

    def json(self):
        return self._payload


@patch.dict(os.environ, {"SEARX_URL": "https://searx.example/"})
def test_searx_query_domains_applied():
    payload = {"results": []}
    with patch.object(_searx.requests, "get", return_value=_FakeResp(payload)) as mock_get:
        SearxSearch("python async", query_domains=["docs.python.org", "github.com"]).search()

    assert mock_get.called
    sent_params = mock_get.call_args.kwargs["params"]
    assert sent_params["q"] == "(site:docs.python.org OR site:github.com) python async"
    assert sent_params["format"] == "json"


@patch.dict(os.environ, {"SEARX_URL": "https://searx.example/"})
def test_searx_query_domains_empty_or_none():
    payload = {"results": []}
    with patch.object(_searx.requests, "get", return_value=_FakeResp(payload)) as mock_get:
        SearxSearch("python async", query_domains=[]).search()
    assert mock_get.call_args.kwargs["params"]["q"] == "python async"

    with patch.object(_searx.requests, "get", return_value=_FakeResp(payload)) as mock_get:
        SearxSearch("python async", query_domains=None).search()
    assert mock_get.call_args.kwargs["params"]["q"] == "python async"


@patch.dict(os.environ, {"SEARX_URL": "https://searx.example/"})
def test_searx_query_domains_filters_empty_whitespace():
    payload = {"results": []}
    with patch.object(_searx.requests, "get", return_value=_FakeResp(payload)) as mock_get:
        SearxSearch("python async", query_domains=["", "   ", "example.com"]).search()
    assert mock_get.call_args.kwargs["params"]["q"] == "(site:example.com) python async"


@patch.dict(os.environ, {"SEARX_URL": "https://searx.example/"})
def test_searx_max_results_non_positive_returns_empty_without_request():
    with patch.object(_searx.requests, "get") as mock_get:
        out_zero = SearxSearch("python async").search(max_results=0)
        out_neg = SearxSearch("python async").search(max_results=-5)

    assert out_zero == []
    assert out_neg == []
    assert not mock_get.called


@patch.dict(os.environ, {"SEARX_URL": "https://searx.example/"})
def test_searx_retries_a_timeout_without_logging_the_query(caplog):
    response = _FakeResp({"results": [{"url": "https://example.com/article"}]})
    timeout = _searx.requests.exceptions.ReadTimeout("read timed out: private-query")
    with patch.object(_searx.requests, "get", side_effect=[timeout, response]) as get:
        results = SearxSearch("private-query", query_domains=["example.com"]).search()

    assert results == [{"href": "https://example.com/article", "body": ""}]
    first, second = get.call_args_list
    assert first == second
    assert first.kwargs["timeout"] == 20
    assert "SearxNG" in caplog.text
    assert "retrying" in caplog.text.lower()
    assert "private-query" not in caplog.text


@patch.dict(os.environ, {"SEARX_URL": "https://searx.example/"})
def test_searx_stops_after_two_timeouts():
    timeout = _searx.requests.exceptions.ConnectTimeout("connection timed out")
    with patch.object(_searx.requests, "get", side_effect=[timeout, timeout]) as get:
        with pytest.raises(_searx.requests.exceptions.Timeout, match="SearxNG.*timed out after 2 attempts"):
            SearxSearch("test").search()
    assert get.call_count == 2


@patch.dict(os.environ, {"SEARX_URL": "https://searx.example/"})
def test_searx_does_not_retry_http_errors():
    response = _searx.requests.Response()
    response.status_code = 403
    with patch.object(_searx.requests, "get", return_value=response) as get:
        with pytest.raises(Exception, match="Error querying SearxNG: .*403"):
            SearxSearch("test").search()
    get.assert_called_once()


@patch.dict(os.environ, {"SEARX_URL": "https://searx.example/"})
def test_searx_preserves_title_when_present():
    payload = {
        "results": [
            {
                "url": "https://example.com/doc",
                "title": "Example Doc",
                "content": "Doc snippet"
            },
            {
                "url": "https://example.com/notitle",
                "content": "No title snippet"
            }
        ]
    }
    with patch.object(_searx.requests, "get", return_value=_FakeResp(payload)):
        results = SearxSearch("python async").search(max_results=10)

    assert len(results) == 2
    assert results[0] == {
        "href": "https://example.com/doc",
        "body": "Doc snippet",
        "title": "Example Doc"
    }
    assert results[1] == {
        "href": "https://example.com/notitle",
        "body": "No title snippet"
    }
