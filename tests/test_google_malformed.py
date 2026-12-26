"""GoogleSearch must tolerate malformed CSE items / response shapes."""

from __future__ import annotations

from unittest.mock import MagicMock, patch

from gpt_researcher.retrievers.google.google import GoogleSearch


def _searcher():
    g = GoogleSearch.__new__(GoogleSearch)
    g.query = "q"
    g.headers = {}
    g.query_domains = None
    g.api_key = "k"
    g.cx_key = "cx"
    return g


def test_google_skips_non_dict_and_missing_link():
    g = _searcher()
    payload = {
        "items": [
            {"title": "A", "link": "https://a.example", "snippet": "sa"},
            "not-a-dict",
            {"title": "No link"},
            {"title": "YT", "link": "https://youtube.com/watch?v=1", "snippet": "y"},
            {"link": "https://b.example"},  # title/snippet optional
        ]
    }
    resp = MagicMock(status_code=200, text='{}')
    with patch(
        "gpt_researcher.retrievers.google.google.requests.get", return_value=resp
    ), patch(
        "gpt_researcher.retrievers.google.google.json.loads", return_value=payload
    ):
        out = g.search(max_results=10)

    assert out == [
        {"title": "A", "href": "https://a.example", "body": "sa"},
        {"title": "", "href": "https://b.example", "body": ""},
    ]


def test_google_returns_empty_list_on_non_dict_json():
    g = _searcher()
    resp = MagicMock(status_code=200, text='[]')
    with patch(
        "gpt_researcher.retrievers.google.google.requests.get", return_value=resp
    ), patch(
        "gpt_researcher.retrievers.google.google.json.loads", return_value=[]
    ):
        assert g.search() == []


def _run(payload, max_results=10):
    g = _searcher()
    resp = MagicMock(status_code=200, text="{}")
    with patch(
        "gpt_researcher.retrievers.google.google.requests.get", return_value=resp
    ), patch(
        "gpt_researcher.retrievers.google.google.json.loads", return_value=payload
    ):
        return g.search(max_results=max_results)


def test_google_skips_malformed_ipv6_link_and_keeps_valid_results():
    payload = {
        "items": [
            {"title": "A", "link": "https://a.example", "snippet": "sa"},
            {"title": "Bad", "link": "https://[::1/article", "snippet": "x"},
            {"title": "B", "link": "https://b.example", "snippet": "sb"},
        ]
    }
    out = _run(payload)
    assert [r["href"] for r in out] == ["https://a.example", "https://b.example"]


def test_google_malformed_link_beyond_max_results_does_not_abort():
    items = [
        {"title": str(i), "link": f"https://{i}.example", "snippet": ""}
        for i in range(9)
    ]
    items.append({"title": "Bad", "link": "https://[::1/article", "snippet": ""})
    out = _run({"items": items}, max_results=3)
    assert [r["href"] for r in out] == [
        "https://0.example",
        "https://1.example",
        "https://2.example",
    ]


def test_google_skips_non_string_link():
    payload = {
        "items": [
            {"title": "Bad", "link": 123, "snippet": ""},
            {"title": "A", "link": "https://a.example", "snippet": "sa"},
        ]
    }
    out = _run(payload)
    assert [r["href"] for r in out] == ["https://a.example"]
