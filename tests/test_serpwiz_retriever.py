"""SerpWiz retriever request building, pagination and result normalization."""

from unittest.mock import MagicMock, patch

from gpt_researcher.retrievers.serpwiz.serpwiz import SerpWizSearch


def _resp(payload):
    resp = MagicMock()
    resp.json.return_value = payload
    return resp


def _page(start, count, next_page=True):
    return {
        "results": [
            {"position": i, "url": f"https://e{i}.example", "title": f"t{i}", "description": f"b{i}"}
            for i in range(start, start + count)
        ],
        "next_page": start // 10 + 2 if next_page else None,
    }


def test_sends_query_filters_and_api_key(monkeypatch):
    monkeypatch.setenv("SERPWIZ_API_KEY", "k")
    with patch("requests.get", return_value=_resp(_page(1, 10))) as get:
        out = SerpWizSearch(
            "q", query_domains=["a.example"], country="us", language="en", time_range="qdr:w", exclude_sites=["x.example"]
        ).search(max_results=3)

    assert get.call_count == 1
    assert get.call_args.args[0] == "https://api.serpwiz.com/v1/google/search"
    assert get.call_args.kwargs["headers"] == {"X-API-Key": "k"}
    assert get.call_args.kwargs["params"] == {
        "q": "(site:a.example) q -site:x.example",
        "gl": "us",
        "hl": "en",
        "tbs": "qdr:w",
        "page": 1,
    }
    assert out == [{"title": f"t{i}", "href": f"https://e{i}.example", "body": f"b{i}"} for i in (1, 2, 3)]


def test_fetches_more_pages_for_more_than_ten_results(monkeypatch):
    monkeypatch.setenv("SERPWIZ_API_KEY", "k")
    with patch("requests.get", side_effect=[_resp(_page(1, 10)), _resp(_page(11, 10))]) as get:
        out = SerpWizSearch("q").search(max_results=15)

    assert [c.kwargs["params"]["page"] for c in get.call_args_list] == [1, 2]
    assert len(out) == 15


def test_stops_when_there_is_no_next_page(monkeypatch):
    monkeypatch.setenv("SERPWIZ_API_KEY", "k")
    with patch("requests.get", return_value=_resp(_page(1, 4, next_page=False))) as get:
        out = SerpWizSearch("q").search(max_results=20)

    assert get.call_count == 1
    assert len(out) == 4


def test_skips_items_without_url_and_handles_bad_payloads(monkeypatch):
    monkeypatch.setenv("SERPWIZ_API_KEY", "k")
    payload = {"results": [{"title": "t"}, "nope", {"url": "https://ok.example"}]}
    with patch("requests.get", return_value=_resp(payload)):
        assert SerpWizSearch("q").search() == [{"title": "", "href": "https://ok.example", "body": ""}]
    for bad in ({"results": "nope"}, {"error": {"code": "unauthorized"}}, ["not", "a", "dict"]):
        with patch("requests.get", return_value=_resp(bad)):
            assert SerpWizSearch("q").search() == []


def test_api_base_can_be_overridden(monkeypatch):
    monkeypatch.setenv("SERPWIZ_API_KEY", "k")
    monkeypatch.setenv("SERPWIZ_API_BASE", "https://proxy.example/")
    with patch("requests.get", return_value=_resp({"results": []})) as get:
        SerpWizSearch("q").search()
    assert get.call_args.args[0] == "https://proxy.example/v1/google/search"
