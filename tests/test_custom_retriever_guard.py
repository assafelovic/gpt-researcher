"""CustomRetriever.search must always return a clean list of dict results."""

from __future__ import annotations

import importlib.util
import pathlib
from unittest.mock import MagicMock, patch

import requests

_PATH = (
    pathlib.Path(__file__).resolve().parent.parent
    / "gpt_researcher"
    / "retrievers"
    / "custom"
    / "custom.py"
)
_spec = importlib.util.spec_from_file_location("_custom_under_test", _PATH)
_mod = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(_mod)
CustomRetriever = _mod.CustomRetriever


def _make(endpoint="https://example.test/search"):
    with patch.dict("os.environ", {"RETRIEVER_ENDPOINT": endpoint}, clear=False):
        return CustomRetriever(query="q")


def test_custom_returns_empty_list_on_http_error():
    c = _make()
    resp = MagicMock()
    resp.raise_for_status.side_effect = requests.HTTPError("boom")
    with patch.object(_mod.requests, "get", return_value=resp):
        out = c.search()
    assert out == []


def test_custom_returns_empty_list_on_null_json():
    c = _make()
    resp = MagicMock()
    resp.raise_for_status.return_value = None
    resp.json.return_value = None
    with patch.object(_mod.requests, "get", return_value=resp):
        out = c.search()
    assert out == []


def test_custom_returns_empty_list_on_non_list_json():
    c = _make()
    resp = MagicMock()
    resp.raise_for_status.return_value = None
    resp.json.return_value = {"url": "x"}
    with patch.object(_mod.requests, "get", return_value=resp):
        out = c.search()
    assert out == []


def test_custom_returns_list_payload():
    c = _make()
    payload = [{"url": "https://a", "raw_content": "hi"}]
    resp = MagicMock()
    resp.raise_for_status.return_value = None
    resp.json.return_value = payload
    with patch.object(_mod.requests, "get", return_value=resp) as get:
        out = c.search()
    assert out == payload
    assert get.call_args.kwargs.get("timeout") == 20


def test_custom_skips_non_dict_and_url_less_items():
    c = _make()
    payload = [
        "not-a-dict",
        None,
        {"raw_content": "no url"},
        {"url": "https://ok.example", "raw_content": "body"},
        {"href": "https://alt.example", "body": "alt body"},
    ]
    resp = MagicMock()
    resp.raise_for_status.return_value = None
    resp.json.return_value = payload
    with patch.object(_mod.requests, "get", return_value=resp):
        out = c.search()
    assert out == [
        {"url": "https://ok.example", "raw_content": "body"},
        {"url": "https://alt.example", "raw_content": "alt body"},
    ]


def test_custom_uses_first_nonblank_string_from_url_then_href():
    with patch.object(_mod.requests, "get") as get:
        get.return_value.json.return_value = [
            {"url": " \t", "href": " https://a.example ", "raw_content": "a"},
            {"url": 42, "href": "https://b.example", "body": "b"},
            {"url": " https://c.example ", "href": "https://alt.example", "body": "c"},
        ]
        results = _make().search()

    assert results == [
        {"url": "https://a.example", "raw_content": "a"},
        {"url": "https://b.example", "raw_content": "b"},
        {"url": "https://c.example", "raw_content": "c"},
    ]


def test_custom_unusable_urls_do_not_count_toward_max_results():
    valid = {"url": "https://ok.example", "raw_content": "keep"}
    with patch.object(_mod.requests, "get") as get:
        get.return_value.json.return_value = [
            {"url": "  ", "href": 42},
            {"url": 42, "href": "\n"},
            valid,
            {"url": "https://extra.example"},
        ]
        assert _make().search(max_results=1) == [valid]


def test_custom_uses_nonblank_text_without_stripping_the_content():
    with patch.object(_mod.requests, "get") as get:
        get.return_value.json.return_value = [
            {"url": "https://a.example", "raw_content": "  first\n", "body": "ignore"},
            {"url": "https://b.example", "raw_content": 42, "body": "  second\n"},
            {"url": "https://c.example", "raw_content": " \t", "body": "third"},
            {"url": "https://d.example", "raw_content": {"text": "bad"}, "body": ["bad"]},
            {"url": "https://e.example", "body": " \n"},
        ]
        out = _make().search()

    assert out == [
        {"url": "https://a.example", "raw_content": "  first\n"},
        {"url": "https://b.example", "raw_content": "  second\n"},
        {"url": "https://c.example", "raw_content": "third"},
        {"url": "https://d.example", "raw_content": ""},
        {"url": "https://e.example", "raw_content": ""},
    ]
