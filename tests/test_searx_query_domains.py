"""SearxSearch query, result and request failure handling."""

import importlib.util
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


def _response(status, body):
    response = _searx.requests.Response()
    response.status_code = status
    response._content = body
    return response


@patch.dict(os.environ, {"SEARX_URL": "https://searx.example/"})
def test_timeout_replays_the_same_search_once(caplog):
    search = SearxSearch("private topic", query_domains=["example.org"])
    timeout = _searx.requests.ReadTimeout("private topic")
    success = _response(200, b'{"results": [{"url": "https://example.org/"}]}')

    with patch.object(_searx.requests, "get", side_effect=[timeout, success]) as get:
        assert search.search() == [{"href": "https://example.org/", "body": ""}]

    first, retry = get.call_args_list
    assert first == retry
    assert first.kwargs["timeout"] == 20
    assert "retry" in caplog.text.lower()
    assert "private topic" not in caplog.text


@patch.dict(os.environ, {"SEARX_URL": "https://searx.example/"})
def test_repeated_timeout_is_bounded():
    with patch.object(_searx.requests, "get", side_effect=_searx.requests.ConnectTimeout) as get:
        with pytest.raises(_searx.requests.Timeout, match="SearxNG"):
            SearxSearch("weather").search()
    assert get.call_count == 2


@pytest.mark.parametrize(
    "status, message",
    [(200, "Error parsing SearxNG response"), (503, "Error querying SearxNG: .*503")],
)
@patch.dict(os.environ, {"SEARX_URL": "https://searx.example/"})
def test_non_json_response_is_classified_by_status_without_retry(status, message):
    response = _response(status, b"<html>Service unavailable</html>")
    with patch.object(_searx.requests, "get", return_value=response) as get:
        with pytest.raises(Exception, match=message):
            SearxSearch("weather").search()
    get.assert_called_once()
