import json
from unittest.mock import MagicMock, patch

import pytest

from gpt_researcher.retrievers.google.google import GoogleSearch


def _search(items, max_results=10):
    response = MagicMock(status_code=200, text=json.dumps({"items": items}))
    search = GoogleSearch(
        "test query",
        headers={"google_api_key": "test-key", "google_cx_key": "test-cx"},
    )
    with patch(
        "gpt_researcher.retrievers.google.google.requests.get",
        return_value=response,
    ):
        return search.search(max_results=max_results)


@pytest.mark.parametrize(
    "youtube_host",
    [
        "youtube.com.",
        "www.youtube.com.",
        "m.youtube.com.",
        "www.YouTube.com.:443",
    ],
)
def test_google_search_filters_youtube_host_with_trailing_root_dot(youtube_host):
    # A trailing DNS root dot denotes the same host, so the YouTube
    # exclusion must apply exactly as it does without the dot; otherwise
    # the video occupies a max_results slot meant for an article.
    result = _search(
        [
            {
                "title": "Video",
                "link": f"https://{youtube_host}/watch?v=test",
                "snippet": "video result",
            },
            {
                "title": "Article",
                "link": "https://example.com/article",
                "snippet": "article result",
            },
        ],
        max_results=1,
    )

    assert result == [
        {
            "title": "Article",
            "href": "https://example.com/article",
            "body": "article result",
        }
    ]


@pytest.mark.parametrize(
    "link",
    [
        "https://example.com./article",
        "https://notyoutube.com./article",
        "https://youtube.com.example.org./article",
    ],
)
def test_google_search_preserves_non_youtube_trailing_dot_hosts(link):
    result = _search(
        [{"title": "Article", "link": link, "snippet": "article result"}],
        max_results=1,
    )

    assert result == [{"title": "Article", "href": link, "body": "article result"}]
