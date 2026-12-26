"""Offline coverage for the replayed context-filter evaluation."""

import asyncio
import importlib
import json
import sys
from unittest.mock import AsyncMock

import pytest


@pytest.mark.parametrize("malformed", ["[null]", "[true]", "[0.5]", "[2]", '["0"]'])
def test_invalid_passage_verdict_does_not_break_replay(tmp_path, monkeypatch, malformed):
    monkeypatch.setenv("OPENAI_API_KEY", "offline-test")
    judge = importlib.import_module("evals.context_filter.judge")
    records = tmp_path / "embeddings"
    records.mkdir()
    answers = {"valid": "[0]", "invalid": malformed, "no matches": "[]"}
    for case in answers:
        row = {
            "id": case,
            "kind": "research",
            "strategy": "embeddings",
            "query": case,
            "report": "report",
            "context": "Source: first\nPassage one\nSource: second\nPassage two",
            "error": None,
            "filter_seconds": 0,
            "context_tokens": 10,
            "write_seconds": 0,
            "filter_cost": 0,
            "write_cost": 0,
        }
        (records / f"{case}.json").write_text(json.dumps(row), encoding="utf-8")

    async def reply(model, prompt):
        assert "Below are 2 numbered passages" in prompt
        query = prompt.splitlines()[0].removeprefix("Research question: ")
        return answers[query]

    monkeypatch.setattr(judge, "ask", AsyncMock(side_effect=reply))
    monkeypatch.setattr(sys, "argv", ["judge", "--results", str(tmp_path)])
    asyncio.run(judge.main())

    rows = json.loads((tmp_path / "scored_vs_embeddings.json").read_text(encoding="utf-8"))
    assert {row["id"]: row["precision"] for row in rows} == {
        "valid": 0.5,
        "invalid": None,
        "no matches": 0.0,
    }
    [summary] = json.loads((tmp_path / "summary_vs_embeddings.json").read_text(encoding="utf-8"))
    assert summary["precision"] == 0.25
