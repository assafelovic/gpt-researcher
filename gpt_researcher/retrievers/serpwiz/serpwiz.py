# SerpWiz Google Search Retriever

# libraries
import math
import os

import requests


class SerpWizSearch():
    """
    SerpWiz Google Search Retriever with support for country, language, and date filtering
    """
    def __init__(self, query, query_domains=None, country=None, language=None, time_range=None, exclude_sites=None):
        """
        Initializes the SerpWizSearch object
        Args:
            query (str): The search query string.
            query_domains (list, optional): List of domains to include in the search. Defaults to None.
            country (str, optional): Country code for search results (e.g., 'us', 'kr', 'jp'). Defaults to None.
            language (str, optional): Language code for search results (e.g., 'en', 'ko', 'ja'). Defaults to None.
            time_range (str, optional): Time range filter (e.g., 'qdr:h', 'qdr:d', 'qdr:w', 'qdr:m', 'qdr:y'). Defaults to None.
            exclude_sites (list, optional): List of sites to exclude from search results. Defaults to None.
        """
        self.query = query
        self.query_domains = query_domains or None
        self.country = country or os.getenv("SERPWIZ_REGION")
        self.language = language or os.getenv("SERPWIZ_LANGUAGE")
        self.time_range = time_range or os.getenv("SERPWIZ_TIME_RANGE")
        self.exclude_sites = exclude_sites or self._get_exclude_sites_from_env()
        self.api_key = self.get_api_key()
        self.api_base = os.getenv("SERPWIZ_API_BASE", "https://api.serpwiz.com").rstrip("/")

    def _get_exclude_sites_from_env(self):
        """
        Gets the list of sites to exclude from environment variables
        Returns:
            list: List of sites to exclude
        """
        exclude_sites_env = os.getenv("SERPWIZ_EXCLUDE_SITES", "")
        if exclude_sites_env:
            return [site.strip() for site in exclude_sites_env.split(",") if site.strip()]
        return []

    def get_api_key(self):
        """
        Gets the SerpWiz API key
        Returns:
            str: The API key
        """
        try:
            api_key = os.environ["SERPWIZ_API_KEY"]
        except Exception:
            raise Exception("SerpWiz API key not found. Please set the SERPWIZ_API_KEY environment variable. "
                            "You can get a key at https://serpwiz.com/dashboard/keys")
        return api_key

    def _build_query(self):
        query_with_filters = self.query

        if self.exclude_sites:
            for site in self.exclude_sites:
                query_with_filters += f" -site:{site}"

        if self.query_domains and len(self.query_domains) > 0:
            clean_domains = [
                d.strip()
                for d in self.query_domains
                if isinstance(d, str) and d.strip()
            ]
            if clean_domains:
                domain_query = " OR ".join(f"site:{domain}" for domain in clean_domains)
                query_with_filters = f"({domain_query}) {query_with_filters}"

        return query_with_filters

    def search(self, max_results=7):
        """
        Searches the query with optional country, language, and time filtering.
        SerpWiz returns up to 10 results per page, so larger requests fetch more pages.
        Returns:
            list: List of search results with title, href, and body
        """
        if max_results <= 0:
            return []

        query_with_filters = self._build_query()
        print(f"Searching with query {query_with_filters}...")

        # See https://serpwiz.com/docs/google-search for the request format.
        url = f"{self.api_base}/v1/google/search"
        headers = {"X-API-Key": self.api_key}

        params = {"q": query_with_filters}
        if self.country:
            params["gl"] = self.country
        if self.language:
            params["hl"] = self.language
        if self.time_range:
            params["tbs"] = self.time_range

        search_results = []
        for page in range(1, math.ceil(max_results / 10) + 1):
            try:
                resp = requests.get(url, params={**params, "page": page}, headers=headers, timeout=10)
                payload = resp.json()
            except Exception:
                break
            if not isinstance(payload, dict):
                break

            results = payload.get("results") or []
            if not isinstance(results, list):
                break

            for result in results:
                if not isinstance(result, dict):
                    continue
                href = result.get("url") or ""
                if not href:
                    continue
                search_results.append(
                    {
                        "title": result.get("title") or "",
                        "href": href,
                        "body": result.get("description") or "",
                    }
                )

            if len(search_results) >= max_results or not payload.get("next_page"):
                break

        return search_results[:max_results]
