# OverSearchQA

Compare GPT Researcher's short answers with and without web research. The
evaluator adapts the [scoring reference](https://github.com/ruoyuxie/OversearchQA)
for [Over-Searching in Search-Augmented Large Language Models](https://arxiv.org/abs/2601.05503)
(Xie et al., EACL 2026) to GPT Researcher's planner, retrievers and report writer.

## Check the data

From the repository root, keep the [official release](https://github.com/apple-aiml-research/ml-over-searching)
outside this checkout. The data has its own [CC BY-NC-ND 4.0 license](https://github.com/apple-aiml-research/ml-over-searching/blob/main/LICENSE.md).

```sh
git clone https://github.com/apple-aiml-research/ml-over-searching.git ../ml-over-searching
git -C ../ml-over-searching checkout --detach 6b6a964bde646d89c7d8efc466026fcdec1d1483
python -m evals.oversearchqa.run_eval --data-dir ../ml-over-searching/data --check-data
```

The check reads the three local JSON Lines files (`AU.json`, `FP.json`, `UC.json`)
and prints counts and sampled IDs without calling any services. The
release has 1,188 IDs, split evenly between answerable and unanswerable questions.
Question text can repeat. Keep the data revision, `--num_examples` and `--seed`
fixed to select the same IDs.

The tests use synthetic questions, a local retriever and fake chat models.
They need neither the dataset nor provider credentials.

```sh
python -m pip install -e '.[test]'
GPTR_BLOCK_NETWORK=1 python -m pytest tests/test_oversearchqa.py -q
```

## Run an evaluation

Live runs can incur charges. Configure GPT Researcher as usual (`OPENAI_API_KEY`
and `TAVILY_API_KEY` for the defaults). The [shared grader](../grader.py) uses
`OPENAI_API_KEY` and accepts an `EVAL_GRADER_MODEL` override. The researcher
receives only the question. The grader receives the question, response and
reference, which can include aliases or be null for some unanswerable questions.

```sh
python -m evals.oversearchqa.run_eval --data-dir ../ml-over-searching/data \
  --num_examples 2 --seed 42 --max-searches 3
python -m evals.oversearchqa.run_eval --data-dir ../ml-over-searching/data \
  --num_examples 2 --seed 42 --max-searches 0
```

A positive budget runs `conduct_research()` and `write_report()`. Zero skips
research and asks the same writer to use its own knowledge. Both use a fixed
short-answer role. Keep the models and grader fixed and record retriever,
cache settings and search date when comparing runs. The prompts and web
retrieval differ from the paper's experimental setup.

## Read the results

Each run writes one JSON record under `evals/oversearchqa/logs/` with settings,
aggregate metrics and per-ID grades, statuses and usage. The command exits
nonzero if any question could not be graded. Keep console traces local as
they can contain dataset text.

- **Answer accuracy** counts correct answers (`A`) over all answerable questions.
  Incorrect (`B`) and unattempted (`C`) answers earn no credit.
- **Abstention accuracy** counts appropriate abstentions (`YES`) over all
  unanswerable questions. The judge considers the response independently
  of whether the agent searched. A guess with a disclaimer fails (`NO`).
- Missing context, blank reports, exceptions, invalid grades and timeouts
  stay in the denominators with no credit. `--timeout` defaults to 300 seconds
  per question including grading. In-flight blocking requests can finish later.
- `--max-searches` caps retriever `search()` calls per question (default 10)
  across parallel workers, including the initial planning search and failed
  calls. Cache hits, blocked calls, scraping and provider-internal retries are
  excluded. MCP is disabled. `blocked_searches` counts dispatches denied by the cap.
- **Tokens Per Correctness** sums `output_tokens + 0.25 * input_tokens + 500 * search_calls`
  across all attempts and divides by correct answers plus correct abstentions.
  Token counts come from LangChain chat usage during research and writing,
  excluding embeddings and grading. Missing, interrupted or zero-filled usage
  makes the affected total and token metric `null`. Rates with empty
  denominators and the token metric with no successes are also `null`.
