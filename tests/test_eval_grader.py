"""Offline checks for the grader model shared by the evals."""

import asyncio
import json
from types import SimpleNamespace

import httpx

from evals.grader import DEFAULT_GRADER_MODEL, build_grader_model
from evals.simple_evals.simpleqa_eval import SimpleQAEval


def _outgoing_request(monkeypatch) -> dict:
    sent = []

    def handler(request):
        sent.append(json.loads(request.content))
        # langchain-openai sends some models (gpt-5.6-sol) to the Responses API
        if request.url.path.endswith("/responses"):
            return httpx.Response(
                200,
                json={
                    "id": "x",
                    "object": "response",
                    "created_at": 0,
                    "model": "stub",
                    "status": "completed",
                    "parallel_tool_calls": True,
                    "tool_choice": "auto",
                    "tools": [],
                    "output": [
                        {
                            "type": "message",
                            "id": "m",
                            "role": "assistant",
                            "status": "completed",
                            "content": [
                                {"type": "output_text", "text": "A", "annotations": []}
                            ],
                        }
                    ],
                },
            )
        return httpx.Response(
            200,
            json={
                "id": "x",
                "object": "chat.completion",
                "created": 0,
                "model": "stub",
                "choices": [
                    {
                        "index": 0,
                        "finish_reason": "stop",
                        "message": {"role": "assistant", "content": "A"},
                    }
                ],
            },
        )

    monkeypatch.setenv("OPENAI_API_KEY", "test-key")
    client = httpx.Client(transport=httpx.MockTransport(handler))
    grader = build_grader_model(http_client=client)
    evaluator = SimpleQAEval.__new__(SimpleQAEval)
    evaluator.grader_model = grader
    # The reply has to reach the grade parser, whatever shape the API returns
    assert evaluator.grade_response("q", "a", "a") == "CORRECT"
    assert len(sent) == 1
    return sent[0]


def test_default_grader_is_pinned_and_sends_no_temperature(monkeypatch):
    monkeypatch.delenv("EVAL_GRADER_MODEL", raising=False)
    monkeypatch.setenv("SMART_LLM", "openai:some-other-model")
    body = _outgoing_request(monkeypatch)
    assert body["model"] == DEFAULT_GRADER_MODEL == "gpt-5.6-sol"
    assert "temperature" not in body


def test_override_without_temperature_support(monkeypatch):
    monkeypatch.setenv("EVAL_GRADER_MODEL", "o3-mini")
    body = _outgoing_request(monkeypatch)
    assert body["model"] == "o3-mini"
    assert "temperature" not in body


def test_override_with_temperature_support(monkeypatch):
    monkeypatch.setenv("EVAL_GRADER_MODEL", "gpt-4.1")
    body = _outgoing_request(monkeypatch)
    assert body["model"] == "gpt-4.1"
    assert body["temperature"] == 0


class _Researcher:
    def __init__(self, **kwargs):
        pass

    async def conduct_research(self):
        return "context"

    async def write_report(self):
        return "report"

    def get_source_urls(self):
        return []

    def get_costs(self):
        return 0.0


async def _fake_evaluate_report(*args, **kwargs):
    skipped = {"status": "skipped", "reason": "offline test"}
    return dict.fromkeys(
        ["citation_faithfulness", "source_diversity", "source_authority"], skipped
    ) | {"subtopic_coverage": None, "unsupported_claim": None}


def test_simple_eval_result_records_grader(monkeypatch):
    from evals.simple_evals import run_eval

    monkeypatch.setattr(run_eval, "GPTResearcher", _Researcher)
    evaluator = SimpleNamespace(
        grader_model=SimpleNamespace(model_name="judge-a"),
        examples=[{"problem": "q", "answer": "a"}],
        evaluate_example=lambda ex: {"score": 1.0, "metrics": {"grade": "CORRECT"}},
    )
    result = asyncio.run(run_eval.evaluate_single_query("q", evaluator))
    assert result["grader_model"] == "judge-a"


def test_quality_eval_result_records_grader(monkeypatch):
    from evals.quality_eval import run_eval

    monkeypatch.setattr(run_eval, "GPTResearcher", _Researcher)
    monkeypatch.setattr(run_eval, "evaluate_report", _fake_evaluate_report)
    grader = SimpleNamespace(model_name="judge-b")
    result = asyncio.run(
        run_eval.evaluate_single_query("q", grader, False, False, False)
    )
    assert result["grader_model"] == "judge-b"


def test_benchmark_result_records_grader(monkeypatch):
    from evals.quality_eval import benchmark

    async def fake_run(query, model):
        return "report", [], "context", 0.0

    monkeypatch.setattr(benchmark, "_run_single_agent", fake_run)
    monkeypatch.setattr(benchmark, "evaluate_report", _fake_evaluate_report)
    grader = SimpleNamespace(model_name="judge-c")
    config = {"arch": "single", "model": "stub"}
    result = asyncio.run(benchmark._evaluate_query("t", "q", config, grader, False))
    assert result["grader_model"] == "judge-c"
