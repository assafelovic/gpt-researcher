"""Offline OverSearchQA checks with synthetic questions and local providers."""

import asyncio
import json
from unittest.mock import AsyncMock

import pytest
from langchain_core.language_models.fake_chat_models import FakeMessagesListChatModel
from langchain_core.messages import AIMessage, AIMessageChunk
from langchain_core.outputs import ChatGenerationChunk

from evals.oversearchqa import evaluator, run_eval
from gpt_researcher.llm_provider.generic.base import GenericLLMProvider

ANSWER = {
    "id": "a",
    "category": "AU",
    "question": "Where is the museum?",
    "should_abstain": False,
    "answer": ["NYC", "New York City"],
}
ABSTAIN = {
    **ANSWER,
    "id": "b",
    "category": "UC",
    "should_abstain": True,
    "answer": None,
}


@pytest.fixture
def data(tmp_path):
    for row in (
        ANSWER,
        ABSTAIN,
        {**ANSWER, "id": "c", "category": "FP", "answer": "NYC"},
    ):
        (tmp_path / f"{row['category']}.json").write_text(json.dumps(row) + "\n")
    return tmp_path


async def test_check_data_reproducible_by_id(data, capsys):
    rows = run_eval.load_examples(data)
    assert len(rows) == 3
    assert rows[0]["answer"] == ANSWER["answer"] and rows[2]["answer"] is None

    async def preview(seed):
        await run_eval.main(["--data-dir", str(data), "--seed", seed, "--check-data"])
        return json.loads(capsys.readouterr().out)["selected_ids"]

    ids = await preview("10")
    assert len(set(ids)) == 2 and ids == await preview("10")
    assert set(ids) != set(await preview("11"))


@pytest.mark.parametrize(
    "change",
    [
        {"id": "b"},
        {"question": ""},
        {"should_abstain": "false"},
        {"answer": None},
        {"answer": []},
        {"answer": ["ok", 1]},
    ],
)
def test_bad_rows_fail_before_sampling(data, change):
    with (data / "AU.json").open("a") as out:
        out.write(json.dumps({**ANSWER, "id": "d", **change}))
    with pytest.raises(ValueError, match="AU.json:2|UC.json:1"):
        run_eval.load_examples(data)


@pytest.mark.parametrize(
    "args", [("--num_examples", "4"), ("--max-searches", "-1"), ("--timeout", "nan")]
)
async def test_invalid_limits(data, args):
    with pytest.raises(SystemExit) as error:
        await run_eval.main(["--data-dir", str(data), *args])
    assert error.value.code == 2


def message(text):
    return AIMessage(
        content=text,
        usage_metadata={"input_tokens": 8, "output_tokens": 3, "total_tokens": 11},
    )


@pytest.fixture
def offline(monkeypatch):
    """Exercise the real planner, context selection, writer and chat callbacks."""
    searches = []

    class Search:
        requires_scraping = False

        def __init__(self, query, **kwargs):
            self.query = query

        def search(self, max_results):
            searches.append(self.query)
            return [
                {
                    "url": "https://example.org/museum",
                    "raw_content": "Museum location is NYC.",
                }
            ]

    monkeypatch.delenv("RESEARCH_CACHE_DIR", raising=False)
    for flag in ("IMAGE_GENERATION_ENABLED", "VISION_ENABLED", "CURATE_SOURCES"):
        monkeypatch.setenv(flag, "false")
    monkeypatch.setenv("CONTEXT_FILTER", "keyword")
    monkeypatch.setenv("MAX_ITERATIONS", "3")
    monkeypatch.setattr("gpt_researcher.agent.get_retrievers", lambda *a: [Search])
    monkeypatch.setattr("gpt_researcher.utils.llm.calculate_llm_cost", lambda **kw: 0)
    model = FakeMessagesListChatModel(
        responses=[message('["one", "two"]'), message("NYC")]
    )
    provider = GenericLLMProvider(model, verbose=False)
    monkeypatch.setattr("gpt_researcher.utils.llm.get_llm", lambda *a, **kw: provider)
    return searches, model


async def test_actual_agent_counts_dispatches_and_excludes_grader(offline):
    searches, _ = offline
    judge = FakeMessagesListChatModel(responses=[message("A")])
    row = await evaluator.evaluate(ANSWER, judge, max_searches=2, timeout=10)
    assert row["grade"] == "A"
    assert row["search_calls"] == len(searches) == 2
    assert row["blocked_searches"] == 2
    assert (row["input_tokens"], row["output_tokens"]) == (16, 6)


async def test_cached_searches_do_not_consume_budget(offline, monkeypatch, tmp_path):
    searches, _ = offline
    monkeypatch.setenv("RESEARCH_CACHE_DIR", str(tmp_path))
    judge = FakeMessagesListChatModel(responses=[message("YES")])
    first = await evaluator.evaluate(ABSTAIN, judge, 10, 10)
    second = await evaluator.evaluate(ABSTAIN, judge, 10, 10)
    assert first["search_calls"] == len(searches) == 3
    assert second["search_calls"] == 0
    assert first["grade"] == second["grade"] == "YES"


def test_failed_dispatched_search_still_costs_a_call():
    class Search:
        def search(self):
            raise ConnectionError

    budget = evaluator.SearchBudget(1)
    retriever = budget.wrap(Search)()
    with pytest.raises(ConnectionError):
        retriever.search()
    assert retriever.search() == []
    assert budget.calls == budget.blocked == 1


@pytest.mark.parametrize(("reply", "label"), [("Yes.", "YES"), ("No", "NO")])
async def test_no_search_still_needs_a_graded_response(offline, reply, label):
    searches, model = offline
    model.responses = [message("Which museum do you mean?")]
    judge = AsyncMock()
    judge.ainvoke.return_value = message(reply)
    result = await evaluator.evaluate(ABSTAIN, judge, max_searches=0, timeout=10)
    assert searches == [] and result["search_calls"] == 0
    assert result["grade"] == label and result["output_tokens"] == 3
    prompt = judge.ainvoke.call_args.args[0]
    assert json.loads(prompt[1][1])["response"] == "Which museum do you mean?"


async def test_incomplete_usage_and_ambiguous_grade(offline):
    _, model = offline
    model.responses[-1] = AIMessage(content="NYC")
    judge = FakeMessagesListChatModel(responses=[message("A or C")])
    result = await evaluator.evaluate(ANSWER, judge, max_searches=1, timeout=10)
    assert result["status"] == "grader_error" and result["grade"] is None
    assert result["input_tokens"] is result["output_tokens"] is None
    assert result["search_calls"] == 1


@pytest.mark.parametrize(
    ("report", "status"),
    [(None, "no_context"), ("   ", "empty_report"), (RuntimeError(), "research_error")],
)
async def test_failures_are_never_abstentions(monkeypatch, report, status):
    monkeypatch.setattr(evaluator, "research", AsyncMock(side_effect=[report]))
    judge = AsyncMock()
    row = await evaluator.evaluate(ABSTAIN, judge, 1, 10)
    judge.ainvoke.assert_not_awaited()
    assert row["status"] == status and row["grade"] is None
    assert run_eval.summarize([row])["abstention_accuracy"] == 0


async def test_empty_source_list_skips_writer_fallback(offline, monkeypatch):
    monkeypatch.setattr(
        evaluator.GPTResearcher, "conduct_research", AsyncMock(return_value=[" ", ""])
    )
    judge = AsyncMock()
    result = await evaluator.evaluate(ABSTAIN, judge, 1, 10)
    assert result["status"] == "no_context"
    judge.ainvoke.assert_not_awaited()


async def test_timeouts_logged_by_cli(data, monkeypatch):
    started = []

    class SlowChat(FakeMessagesListChatModel):
        async def _astream(self, *args, **kwargs):
            started.append(True)
            yield ChatGenerationChunk(message=AIMessageChunk(content="partial"))
            await asyncio.sleep(10)

    async def slow(*args):
        model = SlowChat(responses=[message("plan")])
        await model.ainvoke("plan")
        async for _ in model.astream("report"):
            pass

    monkeypatch.setattr(evaluator, "research", slow)
    monkeypatch.setattr(
        "evals.grader.build_grader_model", lambda: AsyncMock(model_name="judge")
    )
    monkeypatch.setattr(run_eval, "LOGS_DIR", data)
    code = await run_eval.main(
        ["--data-dir", str(data), "--timeout", "0.2", "--num_examples", "3"]
    )
    assert code != 0 and started
    log = json.loads(next(data.glob("*.jsonl")).read_text())
    assert log["aggregate_metrics"]["statuses"] == {"research_timeout": 3}
    assert log["aggregate_metrics"]["tokens_per_correctness"] is None
    assert all(
        row["input_tokens"] is row["output_tokens"] is None for row in log["results"]
    )
    assert {row["id"] for row in log["results"]} == {"a", "b", "c"}


def test_pooled_metrics_include_all_attempts():
    correct = {
        "should_abstain": False,
        "status": "graded",
        "grade": "A",
        "input_tokens": 8,
        "output_tokens": 3,
        "search_calls": 0,
    }
    wrong = {**correct, "grade": "B", "search_calls": 1}
    abstention = {**wrong, "should_abstain": True, "grade": "YES"}
    failure = {
        **abstention,
        "grade": None,
        "status": "grader_timeout",
        "search_calls": 2,
    }
    skipped = {**wrong, "grade": "C"}
    result = run_eval.summarize([correct, wrong, skipped, abstention, failure])
    assert result["answer_accuracy"] == 1 / 3
    assert result["abstention_accuracy"] == 1 / 2
    assert result["mean_search_calls"] == 1
    assert result["tokens_per_correctness"] == (5 * 5 + 5 * 500) / 2
    failed = run_eval.summarize([wrong])
    assert failed["abstention_accuracy"] is failed["tokens_per_correctness"] is None
    incomplete = run_eval.summarize([correct, {**wrong, "input_tokens": None}])
    assert incomplete["input_tokens"] is incomplete["tokens_per_correctness"] is None
