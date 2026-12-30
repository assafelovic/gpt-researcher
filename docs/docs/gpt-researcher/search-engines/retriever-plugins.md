# Retriever Plugins

GPT Researcher can use a search provider that ships as its own Python package. Install the package, set `RETRIEVER` to the name it registers, and it is used like any built-in retriever. No change to GPT Researcher is needed.

This is the recommended way to add a new search provider. The core project keeps a small set of built-in retrievers; a plugin lets a provider ship, version and support its integration on its own schedule.

## Using a plugin

```bash
pip install gptr-acme-retriever
export RETRIEVER=acme
```

Plugins can be combined with built-in retrievers, e.g. `RETRIEVER=acme,duckduckgo`. Built-in names always take precedence, so a plugin cannot replace `tavily`, `google` or any other shipped retriever.

## Community retrievers

These plugins are distributed and maintained separately from GPT Researcher.
Install them in the same Python environment as GPT Researcher.

| Retriever | Package | Maintainer and support |
| --- | --- | --- |
| AnySearch | [`gpt-researcher-anysearch`](https://pypi.org/project/gpt-researcher-anysearch/) | [anysearch-team/anysearch-gptr](https://github.com/anysearch-team/anysearch-gptr) · [Issues](https://github.com/anysearch-team/anysearch-gptr/issues) |
| Autom | [`gpt-researcher-autom`](https://pypi.org/project/gpt-researcher-autom/) | [automdev/gpt-researcher-autom](https://github.com/automdev/gpt-researcher-autom) · [Issues](https://github.com/automdev/gpt-researcher-autom/issues) |
| cloro | [`gpt-researcher-cloro`](https://pypi.org/project/gpt-researcher-cloro/) | [cloro-dev/gpt-researcher-cloro](https://github.com/cloro-dev/gpt-researcher-cloro) · [Issues](https://github.com/cloro-dev/gpt-researcher-cloro/issues) |
| DeepSeek | [`gpt-researcher-deepseek`](https://github.com/SSStray/gpt-researcher-deepseek/tree/v0.1.0) | [SSStray/gpt-researcher-deepseek](https://github.com/SSStray/gpt-researcher-deepseek) · [Issues](https://github.com/SSStray/gpt-researcher-deepseek/issues) |
| Helve | [`gpt-researcher-helve`](https://pypi.org/project/gpt-researcher-helve/) | [helve-dev/gpt-researcher-helve](https://github.com/helve-dev/gpt-researcher-helve) · [Issues](https://github.com/helve-dev/gpt-researcher-helve/issues) |
| Keenable | [`gpt-researcher-keenable`](https://pypi.org/project/gpt-researcher-keenable/) | [PyPI project page](https://pypi.org/project/gpt-researcher-keenable/) |
| Limecrawl | [`gpt-researcher-limecrawl`](https://pypi.org/project/gpt-researcher-limecrawl/) | [limecrawl/gpt-researcher-limecrawl](https://github.com/limecrawl/gpt-researcher-limecrawl) · [Issues](https://github.com/limecrawl/gpt-researcher-limecrawl/issues) |
| Piloterr | [`gpt-researcher-piloterr`](https://pypi.org/project/gpt-researcher-piloterr/) | [piloterr/gpt-researcher-piloterr](https://github.com/piloterr/gpt-researcher-piloterr) · [Issues](https://github.com/piloterr/gpt-researcher-piloterr/issues) |
| Sciverse | [`gpt-researcher-sciverse`](https://pypi.org/project/gpt-researcher-sciverse/) | [Sciverse-Agent-Tools](https://github.com/opendatalab/Sciverse-Agent-Tools) · [Issues](https://github.com/opendatalab/Sciverse-Agent-Tools/issues) |
| SpecStream | [`gpt-researcher-specstream`](https://pypi.org/project/gpt-researcher-specstream/) | [specstream-tools](https://github.com/specstream/specstream-tools) · [Issues](https://github.com/specstream/specstream-tools/issues) |
| TinyFish | [`gpt-researcher-tinyfish`](https://github.com/KeithZhai/gpt-researcher-tinyfish/tree/v0.1.0) | [KeithZhai/gpt-researcher-tinyfish](https://github.com/KeithZhai/gpt-researcher-tinyfish) · [Issues](https://github.com/KeithZhai/gpt-researcher-tinyfish/issues) |
| WebRouter | [`gpt-researcher-webrouter`](https://pypi.org/project/gpt-researcher-webrouter/) | [yogev-nimble/gpt-researcher-webrouter](https://github.com/yogev-nimble/gpt-researcher-webrouter) · [Issues](https://github.com/yogev-nimble/gpt-researcher-webrouter/issues) |

### AnySearch

[AnySearch](https://www.anysearch.com) is a web search, vertical-domain search (finance, academic,
cybersecurity, legal, code, and more), and URL content extraction API for AI agents.

```bash
pip install gpt-researcher-anysearch
export RETRIEVER=anysearch
export ANYSEARCH_API_KEY="as_sk_your_key"   # optional for quick trials
```

Create an API key at [anysearch.com/console/api-keys](https://www.anysearch.com/console/api-keys)
to raise rate limits and quotas (Free, Pro, and Enterprise tiers). Optional settings:

- `ANYSEARCH_TAG`: vertical-domain tag, such as `finance.quote` or `code.doc`.
- `ANYSEARCH_PARAMS`: parameters for `ANYSEARCH_TAG` as a JSON object (`{"type":"stock"}`) or
  flat `key=value,key=value` pairs.
- `ANYSEARCH_ZONE`: region hint, `cn` or `intl`.
- `ANYSEARCH_LANGUAGE`: language hint, such as `en` or `zh-CN`.
- `ANYSEARCH_FORMAT`: optional result format, `json` or `markdown` (omitted by default).
- `ANYSEARCH_TIMEOUT`: request timeout in seconds (default `30`).
- `ANYSEARCH_MAX_RETRIES`: bounded retries on `HTTP 429` (`0..5`, default `3`).
- `ANYSEARCH_API_BASE_URL`: custom API base URL (default `https://api.anysearch.com`).

The package registers two entry points under `anysearch`:

- `gpt_researcher.retrievers`: searches through `POST /v1/search` (`gpt-researcher >= 0.16.1`).
  Web results return titles, URLs, and summaries (`requires_scraping=True`) so GPT Researcher
  scrapes the pages it selects. URL-less vertical-domain cards carry inline structured text under
  `raw_content` so they are ingested directly without scraping.
- `gpt_researcher.scrapers`: extracts page text through `POST /v1/extract`. Set
  `SCRAPER=anysearch` on GPT Researcher versions that support scraper plugins (`main` / releases
  after `0.17.0`).

Combine with a built-in retriever, e.g. `RETRIEVER=anysearch,duckduckgo`. Domains in
`query_domains` are ignored with a warning because `/v1/search` has no site-restriction parameter.
On failed requests or soft failures, the plugin logs a warning and returns `[]` so a single
failing provider does not abort a research run.

See the [plugin README](https://github.com/anysearch-team/anysearch-gptr#readme) for details.
API access and integration support are provided by the AnySearch team.

### Autom

[Autom](https://www.autom.dev) is a SERP API: it runs the search on Google,
Bing, Brave, DuckDuckGo or Yahoo at the time of the call and returns the results
as JSON.

```bash
pip install gpt-researcher-autom
export RETRIEVER=autom
export AUTOM_API_KEY="your-autom-api-key"
```

Get an API key at [app.autom.dev](https://app.autom.dev). Optional setting:

- `AUTOM_ENGINE`: `google` (default), `bing`, `brave`, `duckduckgo` or `yahoo`.
- Combine with a built-in retriever, e.g. `RETRIEVER=autom,duckduckgo`.

The retriever returns links with their title and snippet, and GPT Researcher
scrapes each page (`requires_scraping=True`). Domains in `query_domains` are
added to the query as `site:` filters. On a missing key or a failed request it
logs a warning and returns no results, so one failing provider does not stop a
research run.

See the [plugin documentation](https://github.com/automdev/gpt-researcher-autom#readme)
for details. API access and integration support are provided by Autom.

### cloro

[cloro](https://cloro.dev) returns live Google and Bing results and AI answers with their
sources. The package registers five retrievers:

- `cloro`: Google organic results (about 10 per search). GPT Researcher scrapes each page.
- `cloro_bing`: Bing organic results (one page per search). GPT Researcher scrapes each page.
- `cloro_aimode`: the Google AI Mode answer under `raw_content`, then the sources it cites.
- `cloro_bing_aimode`: the Bing AI Mode answer under `raw_content`, then the sources it cites.
- `cloro_meta_ai`: the Meta AI answer under `raw_content`, then the sources it cites.

```bash
pip install gpt-researcher-cloro
export CLORO_API_KEY="your-cloro-key"
export RETRIEVER=cloro            # or cloro_bing, cloro_aimode, cloro_bing_aimode, cloro_meta_ai
```

Get an API key at [dashboard.cloro.dev](https://dashboard.cloro.dev/api-keys). `CLORO_COUNTRY`
sets the country (default `US`). Each search is one cloro request and costs credits on the
user's cloro plan. Requires GPT Researcher 0.16.1+. See the
[plugin README](https://github.com/cloro-dev/gpt-researcher-cloro#readme) for the result
shapes and limits. Support is provided by the plugin maintainer.

### DeepSeek

The `deepseek` retriever uses the [DeepSeek Web Search API](https://api-docs.deepseek.com/guides/search/).
It returns the original source URLs so GPT Researcher can fetch the pages and cite them in reports.
Install the plugin in the same Python environment as GPT Researcher (Python 3.12+, GPT Researcher 0.16.1+).

```bash
python -m pip install "gpt-researcher-deepseek @ git+https://github.com/SSStray/gpt-researcher-deepseek.git@v0.1.0"
export RETRIEVER=deepseek
export DEEPSEEK_API_KEY="your-deepseek-api-key"
```

DeepSeek accepts up to 128 characters per query, including any `site:` filters supplied through `query_domains`.

### Helve

[Helve](https://helve.dev) routes web search queries through its `/v1/search`
endpoint (defaulting to automatic provider selection or multi-engine fusion) and
returns normalized links and snippets.

```bash
pip install gpt-researcher-helve
export RETRIEVER=helve
export HELVE_API_KEY="your-helve-api-key"
```

Create an API key at [helve.dev](https://helve.dev). Optional settings:

- `HELVE_SEARCH_PROVIDER`: `auto` (default), `fusion`, `tavily`, `exa`, `brave`,
  or `serper`.
- Combine with a built-in retriever, e.g. `RETRIEVER=helve,duckduckgo`.

Domains in `query_domains` are passed as `include_domains`. Each result returns
`href` and `body`, and on a failed request it logs the error and returns `[]` so
a single failing provider does not stop a research run.

See the [plugin README](https://github.com/helve-dev/gpt-researcher-helve#readme)
for details. API access and integration support are provided by the plugin
maintainer.

### Keenable

`pip install gpt-researcher-keenable`, then set `RETRIEVER=keenable`. It works without an API key; `KEENABLE_API_KEY` is optional.

### Limecrawl

[Limecrawl](https://limecrawl.com) is a public data API for social, video, shopping, ad and search
platforms. For each search, your `FAST_LLM` picks up to 3 of its tools: for example the Meta Ad Library
for a question about ads, TikTok Shop for products, or Reddit comments and YouTube transcripts for opinions.

```bash
pip install gpt-researcher-limecrawl
export RETRIEVER=limecrawl
export LIMECRAWL_API_KEY="your-limecrawl-key"
```

Create an API key at [limecrawl.com](https://limecrawl.com). Optional settings:

- `LIMECRAWL_PLATFORMS`: skip the choice and always search these, any of `reddit`, `youtube`,
  `tiktok`, `threads` and `bluesky`.
- `LIMECRAWL_MAX_CREDITS`: the most credits one search may use (default `6`).
- Combine with a web retriever, e.g. `RETRIEVER=duckduckgo,limecrawl`.

The retriever returns the text under `raw_content` with a link to the source
(`requires_scraping=False`), up to `max_results` per tool. `query_domains` limits the tools to those
platforms. Without a usable choice it searches Reddit, YouTube and TikTok. On a missing key or a failed
request it logs a warning and continues, so one failing tool does not stop a research run.

See the [plugin documentation](https://github.com/limecrawl/gpt-researcher-limecrawl#readme)
for details. API access and integration support are provided by Limecrawl.

### Piloterr

[Piloterr](https://www.piloterr.com) is a web data API that runs Google searches
on its own infrastructure and returns the results as JSON.

```bash
pip install gpt-researcher-piloterr
export RETRIEVER=piloterr
export PILOTERR_API_KEY="your-piloterr-api-key"
```

Get an API key at [app.piloterr.com](https://app.piloterr.com). Combine it with
a built-in retriever, e.g. `RETRIEVER=piloterr,duckduckgo`.

The retriever returns links with their title and snippet, and GPT Researcher
scrapes each page (`requires_scraping=True`). Domains in `query_domains` are
added to the query as `site:` filters. On a missing key or a failed request it
logs a warning and returns no results, so one failing provider does not stop a
research run.

See the [plugin documentation](https://github.com/piloterr/gpt-researcher-piloterr#readme)
for details. API access and integration support are provided by Piloterr.

### Sciverse

[Sciverse](https://sciverse.space/) retrieves scientific literature passages and
resolves citation links through its metadata API. Requires Python 3.12+ and
GPT Researcher 0.16.1+ (installed as a package dependency).

```bash
pip install gpt-researcher-sciverse
export RETRIEVER=sciverse
export SCIVERSE_API_TOKEN="your-sciverse-token"
```

Obtain an API token at [sciverse.space](https://sciverse.space/). Optional settings:

- `SCIVERSE_MODE`: `fast` for keyword retrieval, `balanced` (default) for hybrid
  keyword/vector retrieval, or `quality` for hybrid retrieval with query rewriting.
- `SCIVERSE_BASE_URL`: defaults to `https://api.sciverse.space`.
- Combine with a built-in retriever, e.g. `RETRIEVER=sciverse,duckduckgo`.

Results provide already-retrieved passages under `raw_content`, together with
available titles and abstracts. These are excerpts, **not complete papers**.
The plugin declares `requires_scraping=False` so this evidence is used directly
rather than fetching the citation's publisher page. It accepts `query_domains`
for interface compatibility but **does not apply domain filtering**.

See the [plugin documentation](https://github.com/opendatalab/Sciverse-Agent-Tools/blob/main/packages/gpt-researcher/README.md)
for configuration and development details. API access and integration support
are provided by the plugin maintainer.

### SpecStream

[SpecStream](https://specstream.ai) answers each research sub-query from the live
web through its Search API and returns every result with its source.

```bash
pip install gpt-researcher-specstream
export RETRIEVER=specstream
export SPECSTREAM_API_KEY="your-specstream-key"
```

Create an API key at [specstream.ai](https://specstream.ai). Optional settings:

- `SPECSTREAM_EXTRACT`: set to `true` to read the top results through the
  SpecStream Extract API and hand GPT Researcher their text.
- `SPECSTREAM_BASE_URL`: defaults to `https://api.specstream.ai`.
- Combine with a built-in retriever, e.g. `RETRIEVER=specstream,duckduckgo`.

See the [plugin documentation](https://github.com/specstream/specstream-tools/tree/main/packages/gpt-researcher-specstream#readme)
for configuration details. API access and integration support are provided by
the plugin maintainer.

### TinyFish

[TinyFish Search](https://docs.tinyfish.ai/tinysearch/api/search) is a web search
API for AI agents that returns ranked links with titles and snippets.
Install the plugin in the same Python environment as GPT Researcher (Python 3.12+,
GPT Researcher 0.16.1+).

```bash
python -m pip install "gpt-researcher-tinyfish @ git+https://github.com/KeithZhai/gpt-researcher-tinyfish.git@v0.1.0"
export RETRIEVER=tinyfish
export TINYFISH_API_KEY="your-tinyfish-api-key"
```

Create an API key at [agent.tinyfish.ai/api-keys](https://agent.tinyfish.ai/api-keys).
Optional settings: `TINYFISH_LOCATION` (country code, such as `US`) and
`TINYFISH_LANGUAGE` (such as `en`). GPT Researcher scrapes each result
(`requires_scraping=True`). Domains in `query_domains` are passed as
`include_domains`. On a missing key or a failed request it logs a warning and
returns `[]`, so one failing provider does not stop a research run. Support is
provided by the plugin maintainer.

### WebRouter

[WebRouter](https://github.com/Nimbleway/webrouter) is an open-source library
that puts one interface in front of many web search and page extraction providers.

```bash
pip install 'gpt-researcher-webrouter>=0.2.0'
export RETRIEVER=webrouter          # links, scraped by GPT Researcher
# or
export RETRIEVER=webrouter_extract  # links plus page text read through WebRouter
```

The plugin requires WebRouter 0.17 or later and GPT Researcher 0.16.1 or later.
It passes `use_environment=False`: by default, only keyless backends are used.
Ordinary provider variables such as `EXA_API_KEY` and `TAVILY_API_KEY` are ignored.
Optional settings:

- `WEBROUTER_PROVIDER`: pin one provider, e.g. `you-mcp` or `exa`; a pinned
  provider has no fallback.
- `WEBROUTER_API_KEY`: explicitly configure the selected provider's key through
  your deployment's secret settings. This requires a specific
  `WEBROUTER_PROVIDER`, not `auto`. Only that provider receives the key.
- `WEBROUTER_EXTRACT_PROVIDER` (`webrouter_extract` only): pin one extract
  backend; unset, only keyless extract backends are used.
- Combine with a built-in retriever, e.g. `RETRIEVER=webrouter,arxiv`.

When upgrading from 0.1.0, configure the two plugin-specific settings to keep
using a credentialed provider; ambient provider keys no longer enable it.

`webrouter` returns links with their title and snippet, and GPT Researcher
scrapes each page (`requires_scraping=True`). `webrouter_extract` (0.2.0 or
later) also reads the result pages through WebRouter extract, which falls back
across extract backends, after GPT Researcher's URL safety check. It returns
the page text as `raw_content` (`requires_scraping=False`); any page it cannot
read is left to GPT Researcher's configured scraper. Domains in `query_domains`
are passed to WebRouter as `include_domains`. On a failed search it logs a warning
and returns no results, so one failing provider does not stop a research run.

See the [plugin documentation](https://github.com/yogev-nimble/gpt-researcher-webrouter#readme)
for details. Support is provided by the plugin maintainer.

## Writing a plugin

A plugin is a class with the same shape as the built-in retrievers, registered under the `gpt_researcher.retrievers` [entry-point group](https://packaging.python.org/en/latest/specifications/entry-points/).

```python
# acme_retriever/__init__.py
import os
import requests

from gpt_researcher.retrievers.base import BaseRetriever


class AcmeSearch(BaseRetriever):
    # True: results are links that GPT Researcher should scrape.
    # False: results already carry the page text under "raw_content".
    requires_scraping = True

    def __init__(self, query, query_domains=None):
        self.query = query
        self.query_domains = query_domains or []
        self.api_key = os.environ["ACME_API_KEY"]

    def search(self, max_results=7):
        try:
            response = requests.get(
                "https://api.acme.example/search",
                params={"q": self.query, "limit": max_results},
                headers={"Authorization": f"Bearer {self.api_key}"},
                timeout=20,
            )
            response.raise_for_status()
            items = response.json().get("results", [])
        except (requests.RequestException, ValueError):
            return []
        return [
            {"href": item["url"], "body": item.get("snippet", "")}
            for item in items
            if item.get("url")
        ]
```

```toml
# pyproject.toml
[project]
name = "gptr-acme-retriever"
version = "0.1.0"
dependencies = ["gpt-researcher", "requests"]

[project.entry-points."gpt_researcher.retrievers"]
acme = "acme_retriever:AcmeSearch"
```

The entry-point name (`acme` above) is the value users put in `RETRIEVER`.

### The contract

- `__init__(self, query, query_domains=None)` receives the sub-query and any domain filter.
- `search(self, max_results=7)` returns a list of dicts. Each needs a URL under `href` (or `url`) and may carry a short `body` snippet.
- Set `requires_scraping = False` only if every result includes the full page text under `raw_content`; GPT Researcher will then use it without fetching the page.
- Return `[]` on network or parsing errors instead of raising, so one failing provider does not abort a research run.

If a plugin fails to import, GPT Researcher logs a warning and falls back to the default retriever. Use the snippet in [Testing your Retriever](./test-your-retriever.md) to check your results.

## Scraper plugins

A page scraper can also ship as its own package. Install it, set `SCRAPER` to the name it registers, and GPT Researcher uses it like a built-in scraper (see [Scraping Options](../gptr/scraping.md)). It is registered under the `gpt_researcher.scrapers` entry-point group.

```python
# acme_scraper/__init__.py
import os
import requests


class AcmeScraper:
    def __init__(self, link, session=None):
        self.link = link
        self.session = session
        self.api_key = os.environ["ACME_API_KEY"]
        # Optional: a short reason GPT Researcher reports when scrape() returns no content.
        self.failure_reason = None

    def scrape(self):
        try:
            response = requests.get(
                "https://api.acme.invalid/read",
                params={"url": self.link},
                headers={"Authorization": f"Bearer {self.api_key}"},
                timeout=30,
            )
            response.raise_for_status()
            page = response.json()
        except (requests.RequestException, ValueError):
            self.failure_reason = "REQUEST_ERROR"
            return "", [], ""
        return page.get("markdown", ""), [], page.get("title", "")
```

```toml
# pyproject.toml
[project]
name = "gptr-acme-scraper"
version = "0.1.0"
dependencies = ["gpt-researcher", "requests"]

[project.entry-points."gpt_researcher.scrapers"]
acme = "acme_scraper:AcmeScraper"
```

The entry-point name (`acme` above) is the value users put in `SCRAPER`.

- `__init__(self, link, session=None)` receives the URL and the shared `requests` session, which may be `None`.
- `scrape(self)` returns `(content, image_urls, title)`: the page text (Markdown or plain text), a list of image URLs and the title. Return `("", [], "")` on errors instead of raising, so one failing page does not abort a research run. An optional `async def scrape_async(self)` with the same return value is used instead when present.
- Built-in names (`bs`, `browser`, `tavily_extract`, `firecrawl` and the rest) cannot be replaced by a plugin, and `.pdf` and arXiv links keep their built-in scrapers.
- Plugins are loaded on first use only. If a plugin fails to import, or does not resolve to a class, GPT Researcher logs a warning and raises "Scraper not found." for that name, the same as for an unknown `SCRAPER` value.
