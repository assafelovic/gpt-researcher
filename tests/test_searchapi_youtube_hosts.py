"""Regression for matching only actual YouTube hosts in SearchApi results."""
import importlib.util
import pathlib
from unittest.mock import patch

_PATH = pathlib.Path(__file__).resolve().parents[1] / "gpt_researcher" / "retrievers" / "searchapi" / "searchapi.py"
_spec = importlib.util.spec_from_file_location("_searchapi_under_test", _PATH)
_searchapi = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(_searchapi)


class _Response:
    status_code = 200

    def __init__(self, urls):
        self.urls = urls

    def json(self):
        return {"organic_results": [{"link": url, "title": f"Result {i}", "snippet": "Text"} for i, url in enumerate(self.urls)]}


@patch.dict("os.environ", {"SEARCHAPI_API_KEY": "test-key"})
def test_youtube_text_outside_hostname_does_not_exclude_sources():
    urls = [
        "https://example.org/article/youtube.com",
        "https://myyoutube.com/report",
        "https://www.youtube.com.example.org/report",
        "https://example.org/search?q=youtube.com",
    ]
    with patch.object(_searchapi.requests, "get", return_value=_Response(urls)):
        rows = _searchapi.SearchApiSearch("q").search()
    assert [row["href"] for row in rows] == urls


@patch.dict("os.environ", {"SEARCHAPI_API_KEY": "test-key"})
def test_youtube_hosts_are_excluded_case_insensitively():
    urls = [
        "https://YouTube.COM/watch?v=1",
        "https://M.YouTube.COM/watch?v=2",
        "https://www.youtube.com./watch?v=3",
        "https://www.youtube.com/watch?v=4",
        "https://example.org/report",
    ]
    with patch.object(_searchapi.requests, "get", return_value=_Response(urls)):
        rows = _searchapi.SearchApiSearch("q").search(max_results=1)
    assert [row["href"] for row in rows] == urls[-1:]


@patch.dict("os.environ", {"SEARCHAPI_API_KEY": "test-key"})
def test_unparseable_url_does_not_consume_limit():
    urls = ["https://[invalid", "https://example.org/report"]
    with patch.object(_searchapi.requests, "get", return_value=_Response(urls)):
        rows = _searchapi.SearchApiSearch("q").search(max_results=1)
    assert [row["href"] for row in rows] == urls[-1:]
