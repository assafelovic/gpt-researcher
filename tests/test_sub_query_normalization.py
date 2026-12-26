"""Tests for sub-query response normalization.

`generate_sub_queries` returns the raw output of `json_repair.loads`, which can
be a list, a dict, a bare string, or None depending on what the LLM emits.
Downstream callers (researcher.plan_research) treat the result as a `list[str]`
and call `.append(...)` / iterate over it, so a non-list response crashes the
whole research run. `_normalize_sub_queries` guarantees a flat `list[str]`.
"""

import json
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from gpt_researcher.actions import query_processing
from gpt_researcher.actions.query_processing import _normalize_sub_queries


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("response", "expected"),
    [
        ('[null, false, 0, {}, [], "   "]', ["original query"]),
        ('["  usable query  ", null, false, 0, {}, []]', ["usable query"]),
        ('{"queries": [null, "  usable query  ", {}]}', ["usable query"]),
        ('["first", "second"]', ["first", "second"]),
    ],
)
async def test_generated_queries_ignore_non_string_values(monkeypatch, response, expected):
    monkeypatch.setattr(
        query_processing, "create_chat_completion", AsyncMock(return_value=response)
    )
    config = SimpleNamespace(
        temperature=0.4,
        max_iterations=3,
        strategic_llm_model="test-model",
        strategic_llm_provider="test-provider",
        llm_kwargs={},
    )
    prompts = SimpleNamespace(generate_search_queries_prompt=lambda *args, **kwargs: "plan")

    result = await query_processing.generate_sub_queries(
        "original query", "parent query", "research_report", [], config,
        prompt_family=prompts,
    )

    assert result == expected


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("returned", "max_iterations", "expected"),
    [
        (6, 3, ["query 0", "query 1", "query 2"]),
        (200, 3, ["query 0", "query 1", "query 2"]),
        (2, 3, ["query 0", "query 1"]),
        (6, 5, ["query 0", "query 1", "query 2", "query 3", "query 4"]),
        (6, None, ["query 0", "query 1", "query 2"]),
    ],
)
async def test_generated_queries_respect_max_iterations(
    monkeypatch, returned, max_iterations, expected
):
    """The prompt asks for max_iterations queries; a model that returns more must
    not get more searches, since each query is searched concurrently."""
    response = json.dumps([f"query {i}" for i in range(returned)])
    monkeypatch.setattr(
        query_processing, "create_chat_completion", AsyncMock(return_value=response)
    )
    config = SimpleNamespace(
        temperature=0.4,
        max_iterations=max_iterations,
        strategic_llm_model="test-model",
        strategic_llm_provider="test-provider",
        llm_kwargs={},
    )
    prompts = SimpleNamespace(generate_search_queries_prompt=lambda *args, **kwargs: "plan")

    result = await query_processing.generate_sub_queries(
        "original query", "parent query", "research_report", [], config,
        prompt_family=prompts,
    )

    assert result == expected


@pytest.mark.asyncio
async def test_duplicate_generated_queries_are_searched_once(monkeypatch):
    response = json.dumps(["same", "same", "other", "same"])
    monkeypatch.setattr(
        query_processing, "create_chat_completion", AsyncMock(return_value=response)
    )
    config = SimpleNamespace(
        temperature=0.4,
        max_iterations=3,
        strategic_llm_model="test-model",
        strategic_llm_provider="test-provider",
        llm_kwargs={},
    )
    prompts = SimpleNamespace(generate_search_queries_prompt=lambda *args, **kwargs: "plan")

    result = await query_processing.generate_sub_queries(
        "original query", "parent query", "research_report", [], config,
        prompt_family=prompts,
    )

    assert result == ["same", "other"]


class TestNormalizeSubQueries(unittest.TestCase):
    def test_plain_list(self):
        self.assertEqual(
            _normalize_sub_queries(["a", "b"], "orig"),
            ["a", "b"],
        )

    def test_dict_with_queries_key(self):
        self.assertEqual(
            _normalize_sub_queries({"queries": ["a", "b"]}, "orig"),
            ["a", "b"],
        )

    def test_single_query_dict(self):
        self.assertEqual(
            _normalize_sub_queries({"query": "only one"}, "orig"),
            ["only one"],
        )

    def test_bare_string_response(self):
        self.assertEqual(
            _normalize_sub_queries("just a string", "orig"),
            ["just a string"],
        )

    def test_empty_string_falls_back_to_original_query(self):
        # json_repair returns "" for unparseable output.
        self.assertEqual(
            _normalize_sub_queries("", "original query"),
            ["original query"],
        )

    def test_none_falls_back_to_original_query(self):
        self.assertEqual(
            _normalize_sub_queries(None, "original query"),
            ["original query"],
        )

    def test_strips_and_drops_blanks(self):
        self.assertEqual(
            _normalize_sub_queries(["  a  ", "", "  ", "b"], "orig"),
            ["a", "b"],
        )

    def test_unrecognized_dict_shape_falls_back(self):
        self.assertEqual(
            _normalize_sub_queries({"unexpected": 1}, "original query"),
            ["original query"],
        )


if __name__ == "__main__":
    unittest.main()
