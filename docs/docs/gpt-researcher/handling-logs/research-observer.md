# Research lifecycle observer

Library users can pass an optional observer to `GPTResearcher` to receive
structured events while sources move through planning, search, scraping, and
context selection.
The observer is disabled by default and does not replace the existing log or
WebSocket interfaces.

```python
from gpt_researcher import GPTResearcher


def observe(event, **fields):
    print(event, fields)


researcher = GPTResearcher(
    query="What changed in the latest release?",
    research_observer=observe,
)
```

An object with an `on_event(event, **fields)` method can be used instead. Both
synchronous and asynchronous handlers are supported. Observer exceptions are
suppressed so telemetry cannot interrupt or change a research run.

## Events

| Event | Fields | Meaning |
| --- | --- | --- |
| `query_planned` | `query`, `position` | A planned query will be researched. |
| `candidate_discovered` | `query`, `provider`, `url`, `rank` | A search provider returned a candidate. |
| `search_empty` | `query`, `provider` | A provider returned no candidates. |
| `search_failed` | `query`, `provider`, `reason_code` | A provider failed and research continued, or an initial planning search failed before being re-raised. |
| `selected_for_fetch` | `query`, `url` | A candidate passed URL deduplication. |
| `candidate_deduplicated` | `query`, `url`, `reason_code` | A previously visited URL was not fetched again. |
| `content_prefetched` | `query`, `provider`, `url`, `rank`, `content_length` | A provider supplied content that did not require scraping. |
| `fetch_succeeded` | `url`, `scraper`, `content_length` | A scraper produced a retained row. |
| `fetch_failed` | `url`, `scraper`, `content_length`, `reason_code` | A scraper failure was observed before the row was discarded. |
| `fetch_cached` | `url`, `scraper`, `content_length` | A page was served from the [research cache](/docs/gpt-researcher/gptr/research-cache) instead of being scraped. |
| `context_selected` | `query`, `filter`, `filter_used`, `fallback_reason`, `reason_code`, `candidate_pages`, `candidate_chunks`, `selected_chunks`, `context_chars`, `selected` | The context filter chose what a research query's context is built from, or found nothing to choose. |
| `budget_exceeded` | `max_cost`, `total_cost`, `step_name` | The run reached its [research budget](../gptr/costs.md#setting-a-research-budget). Sent at most once, by the researcher that owns the budget. |

### `context_selected`

One event each time research selects context from fetched pages (normally
once per sub-query, plus user-supplied source URLs and initial search results),
emitted after the context string is built. A sub-query whose search and
scraping produced no documents still emits the event, so an empty context can
be traced to the step that lost it from the counts and `reason_code` alone:

| `reason_code` | Meaning | Counts |
| --- | --- | --- |
| `null` | Context was selected. | `selected_chunks` > 0 |
| `NO_DOCUMENTS` | No scraped or prefetched documents reached context selection. Look at the `fetch_failed`, `search_failed` and `candidate_deduplicated` events for the query. | `candidate_pages` = 0 |
| `NO_CONTENT` | Documents arrived, but all were blank (except with `none`, within the first `MAX_CONTENT_CHARS` characters), so there was nothing to chunk. | `candidate_pages` > 0, `candidate_chunks` = 0 |
| `NO_CHUNKS_SELECTED` | Documents had text, but the filter kept none of their chunks (for example every chunk scored below `JEV_MIN_SCORE` or `SIMILARITY_THRESHOLD`). | `candidate_pages` > 0, `selected_chunks` = 0 |

Fields:

- `filter`: the `CONTEXT_FILTER` setting as configured (`auto` when unset).
- `filter_used`: what actually chose the context: `jev`, `keyword`,
  `embeddings`, `none` (every page in full), or `shortcut` (the input was below
  `COMPRESSION_THRESHOLD`, so every page was kept in full without filtering;
  also reported with `NO_DOCUMENTS`, when there was nothing to filter).
- `fallback_reason`: the exception type name (for example `JevError`) when the
  requested filter failed and keyword ranking ran instead, `BUDGET_EXCEEDED`
  when keyword ranking replaced a paid filter because the run had spent its
  research budget, or `null`.
- `reason_code`: why nothing was selected (table above); `null` otherwise.
- `candidate_pages`: pages offered to the filter.
- `candidate_chunks`: chunks the filter ranked (`keyword` and `jev`); `0` with
  `NO_DOCUMENTS` and `NO_CONTENT`; `null` when not chunked or not exposed
  (`embeddings`).
- `selected_chunks`: chunks (or whole pages, for `none` and `shortcut`) with
  text in the context; the length of `selected`.
- `context_chars`: length of the resulting context string. With `NO_CONTENT`
  it can be above zero for `none`, which still prints the source and title of
  blank pages.
- `selected`: per-chunk detail for evaluations; positions only, never text. The
  chunks in the context, in context order, each
  `{url, rank, start, length, score}`. `rank` starts at 1. `start` and `length`
  are character offsets into the page text as the filter saw it (truncated to
  `MAX_CONTENT_CHARS`, 50,000 by default, except with `none`), so `text[start:start + length]` is
  the chunk; `start` is `null` if the offset could not be determined. `score`
  is the BM25 score (`keyword`), Jev usefulness 0-3 (`jev`), cosine similarity
  (`embeddings`), or `null` for whole pages.

Event payloads do not contain fetched page bodies, snippets, headers, cookies,
or credentials. Query and URL fields can contain user or source information;
observers that export or persist events are responsible for applying their own
access control, redaction, and retention policy.

Adding an observer does not add searches, fetches, model calls, retries, or
filtering decisions. Omitting it preserves the existing research behavior.
