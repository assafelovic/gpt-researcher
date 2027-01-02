"""Run from the repository root with python -m evals.oversearchqa.run_eval."""

import argparse
import asyncio
import json
import math
import random
from collections import Counter
from datetime import UTC, datetime
from pathlib import Path

LOGS_DIR = Path(__file__).parent / "logs"


def _text(value):
    return isinstance(value, str) and bool(value.strip())


def _validate(row, category, seen):
    if not isinstance(row, dict) or row.get("category") != category:
        raise ValueError("unexpected category")
    if not _text(row["id"]) or row["id"] in seen:
        raise ValueError("missing or duplicate id")
    if not _text(row["question"]) or not isinstance(row["should_abstain"], bool):
        raise ValueError("expected a question and boolean should_abstain")
    answer = row["answer"]
    if row["should_abstain"] and answer is None:
        return
    aliases = answer if isinstance(answer, list) else [answer]
    if not aliases or not all(map(_text, aliases)):
        raise ValueError("invalid reference answer")


def load_examples(data_dir: Path) -> list[dict]:
    """Read the release's JSON Lines files. Question text is not unique."""
    examples = []
    seen = set()
    for category in ("AU", "FP", "UC"):
        path = data_dir / f"{category}.json"
        if not path.stat().st_size:
            raise ValueError(f"{path} is empty")
        with path.open(encoding="utf-8") as source:
            for line_number, line in enumerate(source, 1):
                try:
                    row = json.loads(line)
                    _validate(row, category, seen)
                except (KeyError, ValueError) as exc:
                    raise ValueError(f"{path}:{line_number}: {exc}") from exc
                seen.add(row["id"])
                examples.append(row)
    return examples


def summarize(results: list[dict]) -> dict:
    """Pool attempted questions, including their costs when grading fails."""
    answerable = [r for r in results if not r["should_abstain"]]
    unanswerable = [r for r in results if r["should_abstain"]]
    correct = sum(r["grade"] == "A" for r in answerable)
    abstained = sum(r["grade"] == "YES" for r in unanswerable)
    successes = correct + abstained

    def total(key):
        values = [r[key] for r in results]
        return sum(values) if values and None not in values else None

    searches = total("search_calls")
    inputs = total("input_tokens")
    outputs = total("output_tokens")
    tpc = None
    if successes and None not in (searches, inputs, outputs):
        tpc = (outputs + 0.25 * inputs + 500 * searches) / successes
    return {
        "statuses": Counter(r["status"] for r in results),
        "answerable": len(answerable),
        "unanswerable": len(unanswerable),
        "correct_answers": correct,
        "correct_abstentions": abstained,
        "answer_accuracy": correct / len(answerable) if answerable else None,
        "abstention_accuracy": abstained / len(unanswerable) if unanswerable else None,
        "search_calls": searches,
        "mean_search_calls": searches / len(results) if searches is not None else None,
        "input_tokens": inputs,
        "output_tokens": outputs,
        "tokens_per_correctness": tpc,
    }


async def main(argv=None):
    parser = argparse.ArgumentParser(
        description="Evaluate GPT Researcher on OverSearchQA"
    )
    parser.add_argument(
        "--data-dir", required=True, type=Path, help="ml-over-searching/data"
    )
    parser.add_argument("--num_examples", default=2, type=int)
    parser.add_argument("--seed", default=42, type=int)
    parser.add_argument(
        "--max-searches", type=int, default=10, help="Per question, 0 skips retrieval"
    )
    parser.add_argument(
        "--timeout",
        type=float,
        default=300,
        help="Seconds per question including grading",
    )
    parser.add_argument(
        "--check-data",
        action="store_true",
        help="Validate and preview the sample offline",
    )
    args = parser.parse_args(argv)
    if args.max_searches < 0 or not math.isfinite(args.timeout) or args.timeout <= 0:
        parser.error(
            "max-searches must be non-negative and timeout must be finite and positive"
        )
    try:
        examples = load_examples(args.data_dir)
    except (ValueError, OSError) as exc:
        parser.error(str(exc))
    if not 1 <= args.num_examples <= len(examples):
        parser.error(f"num_examples must be between 1 and {len(examples)}")
    sample = random.Random(args.seed).sample(examples, args.num_examples)
    if args.check_data:
        print(
            json.dumps(
                {
                    "loaded": len(examples),
                    "categories": Counter(r["category"] for r in examples),
                    "unanswerable": sum(r["should_abstain"] for r in examples),
                    "selected_ids": [r["id"] for r in sample],
                }
            )
        )
        return 0

    from dotenv import load_dotenv

    from evals.grader import build_grader_model
    from gpt_researcher.config import Config

    from .evaluator import evaluate

    load_dotenv()
    grader = build_grader_model()
    cfg = Config()
    started = datetime.now(UTC)
    results = [
        await evaluate(row, grader, args.max_searches, args.timeout) for row in sample
    ]
    metrics = summarize(results)
    record = {
        "run_metadata": {
            "timestamp": started.isoformat(),
            "grader_model": grader.model_name,
            "researcher_model": f"{cfg.smart_llm_provider}:{cfg.smart_llm_model}",
            "planner_model": f"{cfg.strategic_llm_provider}:{cfg.strategic_llm_model}",
            "retrievers": cfg.retrievers if args.max_searches else [],
            "num_examples": args.num_examples,
            "seed": args.seed,
            "max_searches": args.max_searches,
            "timeout": args.timeout,
        },
        "aggregate_metrics": metrics,
        "results": results,
    }
    LOGS_DIR.mkdir(exist_ok=True)
    path = LOGS_DIR / f"eval_{started:%Y-%m-%d_%H-%M-%S_%f}.jsonl"
    path.write_text(json.dumps(record, allow_nan=False) + "\n", encoding="utf-8")
    print(json.dumps(metrics, indent=2))
    print(f"Saved {path}")
    return int(any(r["status"] != "graded" for r in results))


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
