from typing import Dict, List
from urllib.parse import urlparse

import requests


class SemanticScholarSearch:
    """
    Semantic Scholar API Retriever
    """

    BASE_URL = "https://api.semanticscholar.org/graph/v1/paper/search"
    VALID_SORT_CRITERIA = ["relevance", "citationCount", "publicationDate"]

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

    def search(self, max_results: int = 20) -> List[Dict[str, str]]:
        """
        Perform the search on Semantic Scholar and return results.

        :param max_results: Maximum number of results to retrieve
        :return: List of dictionaries containing title, href, and body of each paper
        """
        if max_results <= 0:
            return []

        domains = self._clean_domains(self.query_domains)
        params = {
            "query": self.query,
            # Filtering happens locally, so ask for a full page when a domain
            # restriction could otherwise starve the result list.
            "limit": 100 if domains else min(max_results, 100),
            "fields": "title,abstract,url,venue,year,authors,isOpenAccess,openAccessPdf",
            "sort": self.sort,
        }

        try:
            response = requests.get(self.BASE_URL, params=params, timeout=10)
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
            href = self._pick_href(pdf.get("url"), result.get("url"), domains)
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
    def _pick_href(pdf_url, landing_url, domains: List[str]) -> str:
        if not domains:
            # Without a restriction keep the historical PDF-only result.
            return pdf_url.strip() if isinstance(pdf_url, str) else ""
        for href in (pdf_url, landing_url):
            if not isinstance(href, str) or not href.strip():
                continue
            href = href.strip()
            host = (urlparse(href).hostname or "").lower().rstrip(".")
            if any(host == domain or host.endswith(f".{domain}") for domain in domains):
                return href
        return ""
