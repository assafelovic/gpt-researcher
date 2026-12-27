from unittest.mock import MagicMock, patch

from gpt_researcher.retrievers.semantic_scholar.semantic_scholar import (
    SemanticScholarSearch,
)

_PAPER = {
    "title": "Paper",
    "isOpenAccess": True,
    "openAccessPdf": {"url": "https://pdf.example/p.pdf"},
    "abstract": "abs",
}
_EXPECTED = [{"title": "Paper", "href": "https://pdf.example/p.pdf", "body": "abs"}]


def _resp(status_code=200, payload=None, headers=None):
    r = MagicMock()
    r.status_code = status_code
    r.headers = headers or {}
    r.raise_for_status = MagicMock()
    r.json.return_value = payload if payload is not None else {"data": [_PAPER]}
    return r


def test_api_key_is_sent_as_header(monkeypatch):
    monkeypatch.setenv("SEMANTIC_SCHOLAR_API_KEY", "secret")
    with patch("requests.get", return_value=_resp()) as mock_get:
        assert SemanticScholarSearch("q").search() == _EXPECTED
    assert mock_get.call_args.kwargs["headers"] == {"x-api-key": "secret"}


def test_no_api_key_sends_no_header(monkeypatch):
    monkeypatch.delenv("SEMANTIC_SCHOLAR_API_KEY", raising=False)
    with patch("requests.get", return_value=_resp()) as mock_get:
        SemanticScholarSearch("q").search()
    assert mock_get.call_args.kwargs["headers"] == {}


def test_blank_api_key_is_ignored(monkeypatch):
    monkeypatch.setenv("SEMANTIC_SCHOLAR_API_KEY", "   ")
    with patch("requests.get", return_value=_resp()) as mock_get:
        SemanticScholarSearch("q").search()
    assert mock_get.call_args.kwargs["headers"] == {}


def test_429_is_retried_then_results_returned():
    responses = [_resp(429, headers={"Retry-After": "1"}), _resp()]
    with patch("requests.get", side_effect=responses) as mock_get, patch(
        "time.sleep"
    ) as mock_sleep:
        assert SemanticScholarSearch("q").search() == _EXPECTED
    assert mock_get.call_count == 2
    mock_sleep.assert_called_once_with(1.0)


def test_persistent_429_returns_empty_with_key_hint(monkeypatch, capsys):
    monkeypatch.delenv("SEMANTIC_SCHOLAR_API_KEY", raising=False)
    with patch("requests.get", return_value=_resp(429)) as mock_get, patch(
        "time.sleep"
    ) as mock_sleep:
        assert SemanticScholarSearch("q").search() == []
    assert mock_get.call_count == SemanticScholarSearch.MAX_RETRIES + 1
    assert mock_sleep.call_count == SemanticScholarSearch.MAX_RETRIES
    assert "SEMANTIC_SCHOLAR_API_KEY" in capsys.readouterr().out


def test_persistent_429_with_key_does_not_suggest_a_key(monkeypatch, capsys):
    monkeypatch.setenv("SEMANTIC_SCHOLAR_API_KEY", "secret")
    with patch("requests.get", return_value=_resp(429)), patch("time.sleep"):
        assert SemanticScholarSearch("q").search() == []
    out = capsys.readouterr().out
    assert "HTTP 429" in out
    assert "SEMANTIC_SCHOLAR_API_KEY" not in out


def test_retry_wait_is_bounded():
    s = SemanticScholarSearch("q")
    assert s._retry_wait(_resp(429, headers={"Retry-After": "3600"}), 0) == (
        SemanticScholarSearch.MAX_RETRY_WAIT
    )
    assert s._retry_wait(_resp(429, headers={"Retry-After": "-4"}), 0) == 0.0


def test_retry_wait_falls_back_to_backoff_without_usable_header():
    s = SemanticScholarSearch("q")
    assert s._retry_wait(_resp(429), 0) == 1.0
    assert s._retry_wait(_resp(429), 1) == 2.0
    date = {"Retry-After": "Wed, 21 Oct 2026 07:28:00 GMT"}
    assert s._retry_wait(_resp(429, headers=date), 1) == 2.0


def test_non_429_error_is_not_retried():
    import requests

    r = _resp(500)
    r.raise_for_status.side_effect = requests.HTTPError("500")
    with patch("requests.get", return_value=r) as mock_get, patch(
        "time.sleep"
    ) as mock_sleep:
        assert SemanticScholarSearch("q").search() == []
    assert mock_get.call_count == 1
    mock_sleep.assert_not_called()
