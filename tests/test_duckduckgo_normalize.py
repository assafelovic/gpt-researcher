import importlib.util
import sys
import types
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest


ROOT = Path(__file__).resolve().parents[1]
MODULE_PATH = ROOT / "gpt_researcher" / "retrievers" / "duckduckgo" / "duckduckgo.py"


# Drop the stubs below once loaded, so they can't leak into later tests.
@patch.dict(sys.modules)
def _load_duckduckgo_module():
    # Load the module file directly so we never import gpt_researcher package
    # (pulling json_repair and other heavy deps is unrelated to this unit).
    utils_mod = types.ModuleType("gpt_researcher.retrievers.utils")
    utils_mod.check_pkg = lambda *a, **k: None
    pkg = types.ModuleType("gpt_researcher")
    retrievers = types.ModuleType("gpt_researcher.retrievers")
    sys.modules.setdefault("gpt_researcher", pkg)
    sys.modules.setdefault("gpt_researcher.retrievers", retrievers)
    sys.modules["gpt_researcher.retrievers.utils"] = utils_mod

    spec = importlib.util.spec_from_file_location(
        "gpt_researcher.retrievers.duckduckgo.duckduckgo", MODULE_PATH
    )
    mod = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = mod
    spec.loader.exec_module(mod)
    return mod


class DuckduckgoNormalizeTests(unittest.TestCase):
    def test_normalizes_href_body_shape(self):
        mod = _load_duckduckgo_module()
        Duckduckgo = mod.Duckduckgo
        retriever = Duckduckgo.__new__(Duckduckgo)
        retriever.query = "python"
        retriever.query_domains = None
        retriever.ddg = MagicMock()
        retriever.ddg.text.return_value = [
            {"link": "https://example.com/a", "snippet": "A", "title": "One"},
            {"url": "https://example.com/b", "description": "B"},
            {"href": "https://example.com/c", "body": "C", "title": "Three"},
            {"title": "no-url"},
        ]
        results = Duckduckgo.search(retriever, max_results=5)
        self.assertEqual(
            results,
            [
                {"href": "https://example.com/a", "body": "A", "title": "One"},
                {"href": "https://example.com/b", "body": "B"},
                {"href": "https://example.com/c", "body": "C", "title": "Three"},
            ],
        )

    def test_empty_or_error_returns_list(self):
        mod = _load_duckduckgo_module()
        Duckduckgo = mod.Duckduckgo
        retriever = Duckduckgo.__new__(Duckduckgo)
        retriever.query = "python"
        retriever.query_domains = None
        retriever.ddg = MagicMock()
        retriever.ddg.text.side_effect = Exception("network")
        self.assertEqual(Duckduckgo.search(retriever), [])

        retriever.ddg.text.side_effect = None
        retriever.ddg.text.return_value = None
        self.assertEqual(Duckduckgo.search(retriever), [])

    def test_long_snippet_capped_to_100_chars(self):
        # gpt_researcher.skills.researcher._search_relevant_source_urls()
        # treats any body over 100 chars as already-fetched full text, which
        # skips the real scrape -- see issue #17. ddgs's ordinary result
        # snippets routinely exceed 100 chars, so this must be capped at the
        # source or every result is wrongly treated as pre-fetched.
        mod = _load_duckduckgo_module()
        Duckduckgo = mod.Duckduckgo
        retriever = Duckduckgo.__new__(Duckduckgo)
        retriever.query = "python"
        retriever.query_domains = None
        retriever.ddg = MagicMock()
        long_snippet = "y" * 250
        retriever.ddg.text.return_value = [{"href": "https://example.com/a", "body": long_snippet}]
        results = Duckduckgo.search(retriever, max_results=5)
        self.assertEqual(len(results[0]["body"]), 100)
        self.assertEqual(results[0]["body"], long_snippet[:100])


def _search_results(rows):
    module = _load_duckduckgo_module()
    retriever = module.Duckduckgo.__new__(module.Duckduckgo)
    retriever.query = "python"
    retriever.query_domains = None
    retriever.ddg = MagicMock()
    retriever.ddg.text.return_value = rows
    return retriever.search()


@pytest.mark.parametrize("value", [{"text": "bad"}, ["bad"], 123, True])
def test_non_string_body_uses_valid_snippet(value):
    assert _search_results([
        {"href": "https://example.com/a", "body": value, "snippet": "fallback"},
        {"href": "https://example.com/b", "body": "good"},
    ]) == [
        {"href": "https://example.com/a", "body": "fallback"},
        {"href": "https://example.com/b", "body": "good"},
    ]


@pytest.mark.parametrize("value", [{"url": "bad"}, ["bad"], 123, True, "   "])
def test_invalid_href_falls_back_or_skips_without_losing_siblings(value):
    assert _search_results([
        {"href": value, "link": "https://example.com/a", "body": "A"},
        {"href": value, "body": "no usable URL"},
        {"href": "https://example.com/b", "body": "B"},
    ]) == [
        {"href": "https://example.com/a", "body": "A"},
        {"href": "https://example.com/b", "body": "B"},
    ]


@pytest.mark.parametrize("value", [{"text": "bad"}, ["bad"], 123, True])
def test_invalid_optional_title_is_omitted(value):
    assert _search_results([{"href": "https://example.com/a", "title": value}]) == [
        {"href": "https://example.com/a", "body": ""}
    ]


if __name__ == "__main__":
    unittest.main()
