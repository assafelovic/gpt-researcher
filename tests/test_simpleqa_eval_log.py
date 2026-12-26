"""Offline checks for SimpleQA run artifacts."""

import asyncio
import json
from types import SimpleNamespace

import pytest

from evals.simple_evals import run_eval


@pytest.mark.parametrize("all_failed", [False, True])
def test_run_log_retains_errors_when_no_query_succeeds(monkeypatch, tmp_path, all_failed):
    async def evaluate(query, evaluator):
        if all_failed or query == "second question":
            raise RuntimeError("judge unavailable")
        return {
            "query": query,
            "evaluation_grade": "CORRECT",
            "cost": 0.03,
            "latency_seconds": 2.0,
        }

    examples = [{"problem": "first question"}, {"problem": "second question"}]
    monkeypatch.setattr(run_eval, "LOGS_DIR", tmp_path)
    monkeypatch.setattr(run_eval, "_check_env_vars", lambda: None)
    monkeypatch.setattr(run_eval, "build_grader_model", lambda: SimpleNamespace(model_name="judge"))
    monkeypatch.setattr(run_eval, "SimpleQAEval", lambda **kwargs: SimpleNamespace(examples=examples))
    monkeypatch.setattr(run_eval, "evaluate_single_query", evaluate)

    asyncio.run(run_eval.main(num_examples=2))

    (log_file,) = tmp_path.glob("eval_*.jsonl")
    record = json.loads(log_file.read_text(encoding="utf-8"))
    assert record["run_metadata"]["num_examples"] == 2
    assert record["run_metadata"]["grader_model"] == "judge"
    metrics = record["aggregate_metrics"]
    assert metrics["successful"] == (0 if all_failed else 1)
    assert metrics["failed"] == (2 if all_failed else 1)
    assert [row["query"] for row in record["results"]] == ["first question", "second question"]
    assert record["results"][1]["error"] == "judge unavailable"
    assert record["results"][1]["grader_model"] == "judge"
    if all_failed:
        assert record["results"][0]["error"] == "judge unavailable"
        assert "accuracy" not in metrics
    else:
        assert metrics["accuracy"] == 1
        assert metrics["total_cost"] == pytest.approx(0.03)
        assert metrics["avg_latency_seconds"] == 2.0
