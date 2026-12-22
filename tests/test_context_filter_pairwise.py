import asyncio
import json
import sys
from unittest.mock import AsyncMock

import pytest


@pytest.mark.parametrize(
    "replies, expected",
    [
        (("1", '"2"'), {"win": 1, "tie": 0, "loss": 0}),
        (("2", "1"), {"win": 0, "tie": 0, "loss": 1}),
        (("tie", "1"), {"win": 0, "tie": 1, "loss": 0}),
        (("10", "2"), None),
        (("1", "2.5"), None),
    ],
)
def test_pairwise_summary_excludes_invalid_judge_replies(tmp_path, monkeypatch, replies, expected):
    monkeypatch.setenv("OPENAI_API_KEY", "test-key")
    from evals.context_filter import judge

    for strategy in ("embeddings", "jev"):
        folder = tmp_path / strategy
        folder.mkdir()
        row = {
            "strategy": strategy,
            "id": "question",
            "query": "Which source confirms the answer?",
            "report": f"Report from {strategy}",
            "context": "",
            "kind": "open",
            "error": None,
            "filter_seconds": 0.0,
            "context_tokens": 0,
            "write_seconds": 0.0,
            "filter_cost": 0.0,
            "write_cost": 0.0,
        }
        (folder / "question.json").write_text(json.dumps(row), encoding="utf-8")

    ask = AsyncMock(side_effect=replies)
    monkeypatch.setattr(judge, "ask", ask)
    monkeypatch.setattr(sys, "argv", ["judge", "--results", str(tmp_path), "--only", "jev"])
    asyncio.run(judge.main())

    assert ask.await_count == 2
    summary = json.loads((tmp_path / "summary_vs_embeddings_jev.json").read_text(encoding="utf-8"))
    assert summary[0]["pairwise_vs_embeddings"] == expected
