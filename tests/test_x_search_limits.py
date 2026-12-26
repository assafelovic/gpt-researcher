"""Result limits for the X/Twitter retrievers."""

import json
from unittest.mock import patch

import pytest

from gpt_researcher.retrievers.getxapi.getxapi import GetXAPISearch
from gpt_researcher.retrievers.xquik.xquik import XquikSearch


@pytest.mark.parametrize("provider", [GetXAPISearch, XquikSearch])
@pytest.mark.parametrize("limit", [0, -1, 2])
def test_search_respects_result_limit(provider, limit, monkeypatch):
    monkeypatch.setenv("GETXAPI_API_KEY", "test-key")
    monkeypatch.setenv("XQUIK_API_KEY", "test-key")
    tweets = [{"id": str(i), "text": f"tweet {i}"} for i in range(3)]

    with patch("urllib.request.urlopen") as urlopen:
        response = urlopen.return_value.__enter__.return_value
        response.read.return_value = json.dumps({"tweets": tweets}).encode()
        results = provider("query").search(max_results=limit)

    if limit <= 0:
        urlopen.assert_not_called()
        assert results == []
    else:
        urlopen.assert_called_once()
        assert len(results) == limit
