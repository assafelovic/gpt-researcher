# Research Cache

Every research run normally starts from zero. If you run the same query twice, try a different report type, or re-run an evaluation after changing a prompt, GPT Researcher repeats every search API call and scrapes every page again. The research cache keeps search results and scraped pages on disk and reuses them on later runs, so repeated work costs no search credits and finishes faster.

The cache is off by default. Nothing is read or written until you set `RESEARCH_CACHE_DIR`.

## Turning it on

```bash
RESEARCH_CACHE_DIR=~/.cache/gpt-researcher   # unset = disabled (default)
RESEARCH_CACHE_TTL=86400                     # seconds; 0 = never expire
RESEARCH_CACHE_MODE=read_write               # read_write | read_only | refresh
RESEARCH_CACHE_MAX_MB=500                    # oldest entries are removed above this; 0 = no limit
```

The same keys work in a [JSON config file](/docs/gpt-researcher/gptr/config). Nothing else changes in how you call GPT Researcher:

```python
from gpt_researcher import GPTResearcher

researcher = GPTResearcher(query="State of solid-state batteries in 2026")
await researcher.conduct_research()   # searches and scrapes, fills the cache

researcher = GPTResearcher(
    query="State of solid-state batteries in 2026",
    report_type="detailed_report",
)
await researcher.conduct_research()   # repeated searches and pages come from the cache
print(researcher.get_research_cache_stats())
# for example: {'search_hits': 1, 'search_misses': 4, 'scrape_hits': 9, 'scrape_misses': 21, 'writes': 25, 'write_errors': 0}
```

`get_research_cache_stats()` returns an empty dict when the cache is off. Each `GPTResearcher` keeps its own counters, so the sub-researchers that a detailed report or deep research starts report their own hits.

## What is cached

| | Key | Stored |
|---|---|---|
| Search results | retriever and its settings, query, `query_domains` (order ignored), `MAX_SEARCH_RESULTS_PER_QUERY` | The list the retriever returned |
| Scraped pages | `SCRAPER` backend, URL | Page text, title and image candidates |

Retriever settings are everything the retriever reads when it is created: region, language, time range, endpoint, `RETRIEVER_ARG_*` values and API key. Changing any of them starts fresh instead of replaying the old results. Two API keys never share search results.

Scraper settings other than `SCRAPER` are not part of the key. After changing one, for example `FIRECRAWL_SERVER_URL`, run once with `RESEARCH_CACHE_MODE=refresh`.

A few things are never cached:

- **Empty search results and failed scrapes.** A provider outage, a timeout or a block page is not stored, so the next run tries again.
- **MCP retrievers.** Their output depends on LLM tool selection and on the server's state, not only on the query.
- **URLs with a user name or password in them**, and single entries above 10 MB.
- **LLM calls.** Planning, summarizing and writing always run, so a cached run still costs LLM tokens. Only search and scraping are skipped.

The cache sits in front of the network, not the pipeline. Cached pages go through URL deduplication, the context filter, the vector store and source tracking exactly like freshly scraped ones.

## Modes

| `RESEARCH_CACHE_MODE` | Reads | Writes | Use it to |
|---|---|---|---|
| `read_write` (default) | Fresh entries | New results | Save credits and time in everyday use |
| `read_only` | Fresh entries | Nothing | Replay a frozen snapshot, for example to compare prompts or models on identical sources |
| `refresh` | Nothing | New results | Re-warm a stale cache without deleting it first |

With `RESEARCH_CACHE_TTL=0` entries never expire, which pairs well with `read_only` for repeatable evaluations.

## Storage

Each entry is a JSON file under `<RESEARCH_CACHE_DIR>/search/` or `<RESEARCH_CACHE_DIR>/scrape/`, named after the SHA-256 hash of its key, so queries and URLs do not appear in file names. Entries are written to a temporary file first and then renamed into place, so several runs or worker processes can safely share one directory. Entries are never pickled, so a copied or shared cache directory cannot run code.

A cache problem never stops a run. An unreadable or corrupt entry counts as a miss, and a failed write is logged and counted in `write_errors`.

The cache directory holds the text of every page your runs read. Files and directories the cache creates are readable by their owner only. API keys and request headers are never written, only hashed into the key. Search results are stored as returned, including their URLs.

All users of one server share the cache: a page one user's run fetched is served to another run that asks for the same URL. Pages fetched with `ALLOW_PRIVATE_URLS=true` are not served once that setting is off. If your sources are sensitive, leave the cache off or clear it.

The size limit is checked while writing, so the directory can briefly exceed it. A `read_only` run never deletes anything. Set `RESEARCH_CACHE_MAX_MB=0` while recording a snapshot you want to keep.

## Housekeeping

Expired entries are ignored but stay on disk until you remove them:

```python
from gpt_researcher.utils.research_cache import ResearchCache

cache = ResearchCache("~/.cache/gpt-researcher", ttl_seconds=86400)
cache.prune_expired()   # delete expired and unreadable entries
cache.clear()           # delete everything
```

## Observing cache hits

When a page is served from the cache, the [research observer](/docs/gpt-researcher/handling-logs/research-observer) receives a `fetch_cached` event instead of `fetch_succeeded`, so tooling can tell cached pages from live fetches.

## Custom retrievers

A [retriever plugin](/docs/gpt-researcher/search-engines/retriever-plugins) works with the cache if it reads its settings in `__init__` and keeps them on `self`. If its results depend on anything else, set `cacheable = False` on the class.
