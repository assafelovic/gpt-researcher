from itertools import islice
from ..utils import check_pkg

# gpt_researcher.skills.researcher._search_relevant_source_urls() treats
# any search result whose raw_content/body exceeds 100 characters as
# already-fetched full text -- a heuristic meant for retrievers (e.g.
# PubMed Central) that genuinely return full article text inline. ddgs
# populates "body" with an ordinary search-result snippet, which routinely
# exceeds 100 characters, so without this cap every result is wrongly
# treated as already-fetched and the real page is never actually scraped
# (get_source_urls() then returns [] and reports ship with zero verifiable
# citations). Capped here, at the source, rather than patched in
# _search_relevant_source_urls() itself, so any future upstream change to
# that function's classification logic (bug fixes, new bookkeeping) is
# inherited automatically. The truncated snippet is only ever used for
# that classification decision and early-stage sub-query planning -- once
# a URL takes the real scrape path, gpt-researcher fetches and uses the
# actual page content, not this snippet.
_MAX_PREFETCHED_LEN = 100


class Duckduckgo:
    """
    Duckduckgo API Retriever
    """

    # ddgs returns a snippet in "body"; the real page text still has to be
    # fetched.
    requires_scraping = True
    def __init__(self, query, query_domains=None):
        check_pkg('ddgs')
        from ddgs import DDGS
        self.ddg = DDGS()
        self.query = query
        self.query_domains = query_domains or None

    def search(self, max_results=5):
        """
        Performs the search and normalizes ddgs payloads to the shared
        ``{href, body, title?}`` contract used by other retrievers.

        ``ddgs`` historically returned dicts with ``href``/`body` keys; newer
        releases emit ``link``/`url` and ``body`/`snippet`/`description``.
        Downstream research steps expect ``href`` and would KeyError or skip
        sources if the raw ddgs shape is returned unchanged.
        """
        if max_results <= 0:
            return []

        search_query = self.query
        if self.query_domains and len(self.query_domains) > 0:
            clean_domains = [
                d.strip()
                for d in self.query_domains
                if isinstance(d, str) and d.strip()
            ]
            if clean_domains:
                domain_query = " OR ".join([f"site:{domain}" for domain in clean_domains])
                search_query = f"({domain_query}) {self.query}"

        try:
            search_response = self.ddg.text(search_query, region='wt-wt', max_results=max_results)
        except Exception as e:
            print(f"Error: {e}. Failed fetching sources. Resulting in empty response.")
            search_response = []

        if not search_response:
            return []

        def first_text(*values: object) -> str:
            return next((value for value in values if isinstance(value, str) and value.strip()), "")

        normalized = []
        for result in search_response:
            if not isinstance(result, dict):
                continue
            href = first_text(result.get("href"), result.get("link"), result.get("url")).strip()
            if not href:
                continue
            body = first_text(result.get("body"), result.get("snippet"), result.get("description"))
            item = {"href": href, "body": body[:_MAX_PREFETCHED_LEN]}
            title = result.get("title")
            if isinstance(title, str) and title:
                item["title"] = title
            normalized.append(item)

        # Preserve caller-requested max_results even if the client ignored it.
        return list(islice(normalized, max_results))
