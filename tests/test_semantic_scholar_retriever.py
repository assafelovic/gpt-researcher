"""Guards for Semantic Scholar malformed payloads / openAccessPdf shapes."""

from unittest.mock import MagicMock, patch

from gpt_researcher.retrievers.semantic_scholar.semantic_scholar import (
    SemanticScholarSearch,
)


def _resp(payload):
    r = MagicMock()
    r.raise_for_status = MagicMock()
    r.json.return_value = payload
    return r


def test_open_access_pdf_none_does_not_crash():
    payload = {
        "data": [
            {
                "title": "A",
                "isOpenAccess": True,
                "openAccessPdf": None,
                "abstract": "x",
            }
        ]
    }
    with patch("requests.get", return_value=_resp(payload)):
        out = SemanticScholarSearch("q").search()
    assert out == []


def test_open_access_pdf_string_skipped():
    payload = {
        "data": [
            {
                "title": "A",
                "isOpenAccess": True,
                "openAccessPdf": "https://not-a-dict",
                "abstract": "x",
            }
        ]
    }
    with patch("requests.get", return_value=_resp(payload)):
        assert SemanticScholarSearch("q").search() == []


def test_happy_path_url():
    payload = {
        "data": [
            {
                "title": "Paper",
                "isOpenAccess": True,
                "openAccessPdf": {"url": "https://pdf.example/p.pdf"},
                "abstract": "abs",
            }
        ]
    }
    with patch("requests.get", return_value=_resp(payload)):
        out = SemanticScholarSearch("q").search()
    assert out == [
        {"title": "Paper", "href": "https://pdf.example/p.pdf", "body": "abs"}
    ]


def test_request_uses_timeout():
    response = _resp({"data": []})
    with patch("requests.get", return_value=response) as mock_get:
        SemanticScholarSearch("q").search()

    _, kwargs = mock_get.call_args
    assert kwargs["timeout"] == 10


def test_malformed_json_returns_empty():
    response = MagicMock()
    response.raise_for_status = MagicMock()
    response.json.side_effect = ValueError("invalid json")

    with patch("requests.get", return_value=response):
        assert SemanticScholarSearch("q").search() == []


def test_query_domains_filter_results_and_widen_page():
    payload = {
        "data": [
            {
                "title": "Off domain",
                "isOpenAccess": True,
                "openAccessPdf": {"url": "https://example.com/a.pdf"},
                "url": "https://www.semanticscholar.org/paper/a",
                "abstract": "a",
            },
            {
                "title": "On domain PDF",
                "isOpenAccess": True,
                "openAccessPdf": {"url": "https://www.nature.com/b.pdf"},
                "abstract": "b",
            },
            {
                "title": "On domain landing page",
                "isOpenAccess": True,
                "openAccessPdf": {"url": "https://mirror.example.org/c.pdf"},
                "url": "https://media.nature.com/articles/c",
                "abstract": "c",
            },
            {
                "title": "Lookalike domain",
                "isOpenAccess": True,
                "openAccessPdf": {"url": "https://nature.com.evil.com/d.pdf"},
                "abstract": "d",
            },
        ]
    }
    with patch("requests.get", return_value=_resp(payload)) as mock_get:
        out = SemanticScholarSearch(
            "q", query_domains=["https://www.Nature.com/articles"]
        ).search(max_results=10)

    assert [result["href"] for result in out] == [
        "https://www.nature.com/b.pdf",
        "https://media.nature.com/articles/c",
    ]
    assert mock_get.call_args.kwargs["params"]["limit"] == 100
