import os
from typing import Dict, List, Optional

import requests
from urllib.parse import urlparse


class OpenAlexSearch:
    """
    OpenAlex API Retriever.

    OpenAlex (https://openalex.org) is an open catalog of scholarly works.
    No API key is required for default usage.

    Optional environment variables:
    - OPENALEX_EMAIL: adds the caller to OpenAlex's polite pool for more
      predictable rate limits (recommended for production use).
    - OPENALEX_API_KEY: authenticated access with higher rate limits
      (register for free at https://openalex.org/).

    See https://docs.openalex.org/how-to-use-the-api/rate-limits-and-authentication
    for current rate limit details.
    """

    BASE_URL = "https://api.openalex.org/works"
    VALID_SORT_CRITERIA = [
        "relevance_score:desc",
        "cited_by_count:desc",
        "publication_date:desc",
    ]

    def __init__(
        self, query: str, sort: str = "relevance_score:desc", query_domains=None
    ):
        """
        Initialize the OpenAlexSearch class with a query and sort criterion.

        :param query: Search query string.
        :param sort: Sort criterion. One of VALID_SORT_CRITERIA.
        """
        self.query = query
        self.query_domains = query_domains or None
        assert sort in self.VALID_SORT_CRITERIA, f"Invalid sort criterion: {sort}"
        self.sort = sort
        self.email: Optional[str] = os.environ.get("OPENALEX_EMAIL")
        self.api_key: Optional[str] = os.environ.get("OPENALEX_API_KEY")

    def search(self, max_results: int = 20) -> List[Dict[str, str]]:
        """
        Perform the search on OpenAlex and return results.

        :param max_results: Maximum number of results to retrieve (capped at 25 per request).
        :return: List of dictionaries containing title, href, and body of each work.
        """
        if max_results <= 0:
            return []

        domains = self._clean_domains(self.query_domains)
        params = {
            "search": self.query,
            "per_page": 25 if domains else min(max_results, 25),
            "sort": self.sort,
        }
        if self.email:
            params["mailto"] = self.email
        if self.api_key:
            params["api_key"] = self.api_key

        try:
            response = requests.get(self.BASE_URL, params=params, timeout=10)
            response.raise_for_status()
            payload = response.json()
        except (requests.RequestException, ValueError) as e:
            print(f"An error occurred while accessing OpenAlex API: {e}")
            return []

        if not isinstance(payload, dict):
            return []
        results = payload.get("results", [])
        if not isinstance(results, list):
            return []

        search_result = []
        for result in results:
            if not isinstance(result, dict):
                continue
            title = result.get("title") or "No Title"
            href = self._pick_href(result, domains)
            body = self._reconstruct_abstract(result.get("abstract_inverted_index"))

            if href:
                search_result.append(
                    {
                        "title": title,
                        "href": href,
                        "body": body or "Abstract not available",
                    }
                )

        return search_result[:max_results]

    @staticmethod
    def _clean_domains(query_domains) -> List[str]:
        domains = []
        for raw in query_domains or []:
            if not isinstance(raw, str):
                continue
            value = raw.strip().lower()
            if not value:
                continue
            if "://" not in value:
                value = f"//{value}"
            host = urlparse(value).hostname or ""
            host = host.removeprefix("*.").removeprefix("www.").rstrip(".")
            if host and host not in domains:
                domains.append(host)
        return domains

    @staticmethod
    def _href_matches_domains(href: str, domains: List[str]) -> bool:
        host = (urlparse(href).hostname or "").lower().rstrip(".")
        return any(host == domain or host.endswith(f".{domain}") for domain in domains)

    @staticmethod
    def _pick_href(result: dict, domains: List[str]) -> Optional[str]:
        """
        Prefer the open-access PDF URL, then the landing page URL from
        primary_location, then the OpenAlex work URL as fallback.
        """
        oa_location = result.get("best_oa_location")
        if not isinstance(oa_location, dict):
            oa_location = {}
        primary = result.get("primary_location")
        if not isinstance(primary, dict):
            primary = {}

        for href in (
            oa_location.get("pdf_url"),
            primary.get("landing_page_url"),
            oa_location.get("landing_page_url"),
            primary.get("pdf_url"),
            result.get("id"),
        ):
            if isinstance(href, str) and href.strip() and (not domains or OpenAlexSearch._href_matches_domains(href.strip(), domains)):
                return href
        return None

    @staticmethod
    def _reconstruct_abstract(inverted: Optional[dict]) -> Optional[str]:
        """
        OpenAlex returns abstracts as an inverted index (word -> positions).
        Reconstruct the original text.
        """
        if not inverted or not isinstance(inverted, dict):
            return None
        positions: List[tuple] = []
        for word, indexes in inverted.items():
            if not isinstance(indexes, (list, tuple)):
                continue
            for i in indexes:
                try:
                    positions.append((int(i), word))
                except (TypeError, ValueError):
                    continue
        if not positions:
            return None
        positions.sort(key=lambda x: x[0])
        return " ".join(word for _, word in positions)
