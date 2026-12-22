"""fastCRW API search retriever for GPT Researcher.

This module provides the CRWRetriever class for performing web searches
using fastCRW, a Firecrawl-compatible web data engine (single binary;
self-host or managed cloud).
"""

import json
import os

import requests


class CRWRetriever:
    """
    fastCRW API Retriever
    """

    def __init__(
        self, query, headers=None, topic="general", query_domains=None, *, request_headers=None
    ):
        """
        Initializes the CRWRetriever object.

        Args:
            query (str): The search query string.
            headers (dict, optional): Shared retriever configuration, including crw_api_key and crw_api_url.
            request_headers (dict, optional): Extra HTTP headers for the CRW endpoint,
                e.g. {"X-Tenant-ID": "demo"}. Authorization and Content-Type are reserved.
                Requests with extra headers do not follow redirects.
            topic (str, optional): The topic for the search. Defaults to "general".
            query_domains (list, optional): List of domains to include in the search. Defaults to None.
        """
        input_headers = headers or {}
        self.query = query
        self.topic = topic
        self.base_url = self.get_base_url(input_headers)
        self.api_key = self.get_api_key(input_headers)
        self.headers = {
            name: value
            for name, value in (request_headers or {}).items()
            if name.lower() not in {"authorization", "content-type"}
        }
        # A redirect could forward custom gateway headers to another host.
        self._allow_redirects = not self.headers
        self.headers["Content-Type"] = "application/json"
        if self.api_key:
            self.headers["Authorization"] = f"Bearer {self.api_key}"
        self.query_domains = query_domains or None

    def get_api_key(self, headers):
        """
        Gets the fastCRW API key
        Args:
            headers (dict): The headers passed to the retriever.
        Returns:

        """
        api_key = headers.get("crw_api_key")
        if not api_key:
            try:
                api_key = os.environ["CRW_API_KEY"]
            except KeyError:
                print(
                    "CRW API key not found, set to blank. If you need a retriever, please set the CRW_API_KEY environment variable."
                )
                return ""
        return api_key

    def get_base_url(self, headers):
        """
        Gets the fastCRW base URL, allowing self-host overrides.

        Defaults to the managed cloud at https://fastcrw.com/api. Override with
        the CRW_API_URL environment variable (or the crw_api_url header) to point
        at a self-hosted server.
        Args:
            headers (dict): The headers passed to the retriever.
        Returns:
            The base URL (without a trailing slash).
        """
        base_url = headers.get("crw_api_url") or os.environ.get(
            "CRW_API_URL", "https://fastcrw.com/api"
        )
        return base_url.rstrip("/")

    def _search(self, query: str, max_results: int = 10) -> dict:
        """
        Internal search method to send the request to the API.
        """
        if max_results <= 0:
            return {"success": True, "data": []}

        data = {
            "query": query,
            "limit": max_results,
        }

        response = requests.post(
            f"{self.base_url}/v1/search",
            data=json.dumps(data),
            headers=self.headers,
            timeout=100,
            allow_redirects=self._allow_redirects,
        )
        if not self._allow_redirects and response.is_redirect:
            raise requests.HTTPError("Unexpected redirect from CRW endpoint", response=response)
        # Raises a HTTPError if the HTTP request returned an unsuccessful status code
        response.raise_for_status()
        results = response.json()
        # fastCRW wraps responses in a {success, error, data} envelope.
        if results.get("success") is False:
            raise Exception(results.get("error", "fastCRW API search failed."))
        return results

    def search(self, max_results=10):
        """
        Searches the query
        Returns:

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
                domain_query = " OR ".join(
                    [f"site:{domain}" for domain in clean_domains]
                )
                search_query = f"({domain_query}) {self.query}"

        try:
            # Search the query
            results = self._search(search_query, max_results=max_results)
            sources = results.get("data") or []
            if not isinstance(sources, list) or not sources:
                raise Exception("No results found with fastCRW API search.")
            # Return the results. A source missing "url" is unusable, so skip it
            # rather than raising a KeyError that discards the whole result set.
            search_response = []
            for obj in sources:
                if not isinstance(obj, dict):
                    continue
                href = obj.get("url") or ""
                if not href:
                    continue
                item = {
                    "href": href,
                    "body": obj.get("markdown") or obj.get("description") or "",
                }
                title = obj.get("title")
                if title:
                    item["title"] = title
                search_response.append(item)
                if len(search_response) >= max_results:
                    break
        except Exception as e:
            print(f"Error: {e}. Failed fetching sources. Resulting in empty response.")
            search_response = []
        return search_response
