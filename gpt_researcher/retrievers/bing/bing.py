# Bing Search Retriever

# libraries
import os
import requests
import json
import logging
from urllib.parse import urlparse


class BingSearch:
    """
    Bing Search Retriever
    """

    def __init__(self, query, query_domains=None):
        """
        Initializes the BingSearch object
        Args:
            query:
        """
        self.query = query
        self.query_domains = query_domains or None
        self.api_key = self.get_api_key()
        self.logger = logging.getLogger(__name__)

    def get_api_key(self):
        """
        Gets the Bing API key
        Returns:

        """
        try:
            api_key = os.environ["BING_API_KEY"]
        except Exception:
            raise Exception(
                "Bing API key not found. Please set the BING_API_KEY environment variable."
            )
        return api_key

    def search(self, max_results=7) -> list[dict[str]]:
        """
        Searches the query
        Returns:

        """
        if max_results <= 0:
            return []

        print("Searching with query {0}...".format(self.query))
        """Useful for general internet search queries using the Bing API."""

        # Search the query
        url = "https://api.bing.microsoft.com/v7.0/search"

        headers = {
            "Ocp-Apim-Subscription-Key": self.api_key,
            "Content-Type": "application/json",
        }
        search_query = self.query
        if self.query_domains:
            clean_domains = [
                d.strip()
                for d in self.query_domains
                if isinstance(d, str) and d.strip()
            ]
            if clean_domains:
                domain_query = " OR ".join(
                    [f"site:{domain}" for domain in clean_domains]
                )
                search_query = f"({domain_query}) {self.query}"

        params = {
            "responseFilter": "Webpages",
            "q": search_query,
            "count": max_results,
            "setLang": "en-GB",
            "textDecorations": False,
            "textFormat": "HTML",
            "safeSearch": "Strict",
        }

        try:
            resp = requests.get(url, headers=headers, params=params, timeout=20)
            resp.raise_for_status()
        except requests.RequestException as exc:
            self.logger.error(f"Bing search request failed: {exc}")
            return []

        # Preprocess the results
        if resp is None:
            return []
        try:
            search_results = json.loads(resp.text)
            if not isinstance(search_results, dict):
                return []
            web_pages = search_results.get("webPages") or {}
            if not isinstance(web_pages, dict):
                return []
            results = web_pages.get("value") or []
        except Exception as e:
            self.logger.error(
                f"Error parsing Bing search results: {e}. Resulting in empty response."
            )
            return []
        if not results:
            self.logger.warning(f"No search results found for query: {self.query}")
            return []

        # Normalize the results to match the format of the other search APIs.
        # Skip non-dict rows (API drift / error stubs) and empty URLs rather
        # than AttributeError/'NoneType' crashes mid-research.
        search_response = []
        if not isinstance(results, list):
            return []
        for result in results:
            if not isinstance(result, dict):
                continue
            url = result.get("url") or ""
            if not isinstance(url, str) or not url:
                continue
            try:
                # A trailing DNS root dot (www.youtube.com.) is the same host.
                hostname = (urlparse(url).hostname or "").removesuffix(".")
            except ValueError:
                # Malformed URL (e.g. unmatched IPv6 bracket): skip this
                # record instead of losing every valid result collected.
                continue
            # skip youtube results (match the host, not a URL substring)
            if hostname == "youtube.com" or hostname.endswith(".youtube.com"):
                continue
            search_response.append(
                {
                    "title": result.get("name") or "",
                    "href": url,
                    "body": result.get("snippet") or "",
                }
            )

        return search_response[:max_results]
