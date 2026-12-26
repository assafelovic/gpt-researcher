import os
import time
from typing import Dict, List, Optional

import requests


class SemanticScholarSearch:
    """
    Semantic Scholar API Retriever
    """

    BASE_URL = "https://api.semanticscholar.org/graph/v1/paper/search"
    VALID_SORT_CRITERIA = ["relevance", "citationCount", "publicationDate"]
    MAX_RETRIES = 2
    MAX_RETRY_WAIT = 5.0

    def __init__(self, query: str, sort: str = "relevance", query_domains=None):
        """
        Initialize the SemanticScholarSearch class with a query and sort criterion.

        :param query: Search query string
        :param sort: Sort criterion ('relevance', 'citationCount', 'publicationDate')
        """
        self.query = query
        self.query_domains = query_domains or None
        assert sort in self.VALID_SORT_CRITERIA, "Invalid sort criterion"
        # Preserve the exact (camelCase) criterion. The Semantic Scholar API
        # expects ``citationCount`` / ``publicationDate`` verbatim; lowercasing
        # them produced ``citationcount`` / ``publicationdate``, which the API
        # rejects or silently ignores.
        self.sort = sort
        self.api_key: Optional[str] = (
            os.environ.get("SEMANTIC_SCHOLAR_API_KEY") or ""
        ).strip() or None

    def _retry_wait(self, response, attempt: int) -> float:
        retry_after = getattr(response, "headers", {}).get("Retry-After")
        try:
            wait = float(retry_after)
        except (TypeError, ValueError):
            wait = float(2**attempt)
        return min(max(wait, 0.0), self.MAX_RETRY_WAIT)

    def search(self, max_results: int = 20) -> List[Dict[str, str]]:
        """
        Perform the search on Semantic Scholar and return results.

        :param max_results: Maximum number of results to retrieve
        :return: List of dictionaries containing title, href, and body of each paper
        """
        if max_results <= 0:
            return []

        params = {
            "query": self.query,
            "limit": min(max_results, 100),
            "fields": "title,abstract,url,venue,year,authors,isOpenAccess,openAccessPdf",
            "sort": self.sort,
        }

        headers = {"x-api-key": self.api_key} if self.api_key else {}

        try:
            for attempt in range(self.MAX_RETRIES + 1):
                response = requests.get(
                    self.BASE_URL, params=params, headers=headers, timeout=10
                )
                if response.status_code != 429 or attempt == self.MAX_RETRIES:
                    break
                time.sleep(self._retry_wait(response, attempt))
            if response.status_code == 429:
                hint = (
                    ""
                    if self.api_key
                    else " Set SEMANTIC_SCHOLAR_API_KEY for a dedicated rate limit."
                )
                print(f"Semantic Scholar API rate limit reached (HTTP 429).{hint}")
                return []
            response.raise_for_status()
            payload = response.json()
        except (requests.RequestException, ValueError) as e:
            print(f"An error occurred while accessing Semantic Scholar API: {e}")
            return []

        if not isinstance(payload, dict):
            return []
        results = payload.get("data") or []
        if not isinstance(results, list):
            return []

        search_result = []
        for result in results:
            if not isinstance(result, dict):
                continue
            pdf = result.get("openAccessPdf")
            if not (result.get("isOpenAccess") and isinstance(pdf, dict)):
                continue
            href = pdf.get("url") or ""
            if not href:
                continue
            search_result.append(
                {
                    "title": result.get("title") or "No Title",
                    "href": href,
                    "body": result.get("abstract") or "Abstract not available",
                }
            )

        return search_result[:max_results]
