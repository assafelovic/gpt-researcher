"""BingSearch must exclude YouTube by hostname, not by URL substring."""
import importlib.util
import json
import os
import pathlib
from unittest.mock import patch

import pytest

_BING_PATH = (
    pathlib.Path(__file__).resolve().parent.parent
    / "gpt_researcher" / "retrievers" / "bing" / "bing.py"
)
_spec = importlib.util.spec_from_file_location("_bing_yt_under_test", _BING_PATH)
_bing = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(_bing)
BingSearch = _bing.BingSearch


class _FakeResp:
    def __init__(self, payload):
        self.text = json.dumps(payload)

    def raise_for_status(self):
        return None


def _search(urls):
    payload = {
        "webPages": {
            "value": [{"name": "r", "url": u, "snippet": "s"} for u in urls]
        }
    }
    with patch.dict(os.environ, {"BING_API_KEY": "test-key"}):
        with patch.object(_bing.requests, "get", return_value=_FakeResp(payload)):
            return [r["href"] for r in BingSearch("q").search()]


@pytest.mark.parametrize(
    "url",
    [
        "https://youtube.com/watch?v=1",
        "https://www.youtube.com/watch?v=1",
        "https://m.youtube.com/watch?v=1",
        "https://WWW.YouTube.com/watch?v=1",
        "https://www.youtube.com./watch?v=1",
        "https://www.youtube.com:443/watch?v=1",
    ],
)
def test_bing_filters_youtube_hosts(url):
    assert _search([url, "https://example.com/a"]) == ["https://example.com/a"]


@pytest.mark.parametrize(
    "url",
    [
        "https://example.org/article/youtube.com",
        "https://myyoutube.com/report",
        "https://www.youtube.com.example.org/report",
        "https://example.org/search?q=youtube.com",
    ],
)
def test_bing_keeps_non_youtube_hosts_mentioning_youtube(url):
    assert _search([url]) == [url]


def test_bing_skips_non_string_and_malformed_urls():
    assert _search([123, "https://[bad/x", "https://ok.example/a"]) == [
        "https://ok.example/a"
    ]
