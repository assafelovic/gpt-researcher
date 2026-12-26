# Google Custom Search Retriever

# libraries
import os
import requests
import json
from urllib.parse import urlencode, urlparse


class GoogleSearch:
    """
    Google API Retriever
    """
    def __init__(self, query, headers=None, query_domains=None):
        """
        Initializes the GoogleSearch object
        Args:
            query:
        """
        self.query = query
        self.headers = headers or {}
        self.query_domains = query_domains or None
        self.api_key = self.headers.get("google_api_key") or self.get_api_key()  # Use the passed api_key or fallback to environment variable
        self.cx_key = self.headers.get("google_cx_key") or self.get_cx_key()  # Use the passed cx_key or fallback to environment variable

    def get_api_key(self):
        """
        Gets the Google API key
        Returns:

        """
        # Get the API key
        try:
            api_key = os.environ["GOOGLE_API_KEY"]
        except Exception:
            raise Exception("Google API key not found. Please set the GOOGLE_API_KEY environment variable. "
                            "You can get a key at https://developers.google.com/custom-search/v1/overview")
        return api_key

    def get_cx_key(self):
        """
        Gets the Google CX key
        Returns:

        """
        # Get the API key
        try:
            api_key = os.environ["GOOGLE_CX_KEY"]
        except Exception:
            raise Exception("Google CX key not found. Please set the GOOGLE_CX_KEY environment variable. "
                            "You can get a key at https://developers.google.com/custom-search/v1/overview")
        return api_key

    def search(self, max_results=7):
        """
        Searches the query using Google Custom Search API, optionally restricting to specific domains
        Returns:
            list: List of search results with title, href and body
        """
        if max_results <= 0:
            return []

        # Build query with domain restrictions if specified
        search_query = self.query
        if self.query_domains:
            valid_domains = [
                d.strip() for d in self.query_domains if isinstance(d, str) and d.strip()
            ]
            if valid_domains:
                domain_query = " OR ".join([f"site:{domain}" for domain in valid_domains])
                search_query = f"({domain_query}) {self.query}"

        print("Searching with query {0}...".format(search_query))

        # URL-encode every parameter. Interpolating the raw query broke any
        # search containing reserved characters (e.g. "&" in "AT&T" added a
        # spurious param, "#" truncated the rest of the query).
        query_string = urlencode(
            {
                "key": self.api_key,
                "cx": self.cx_key,
                "q": search_query,
                "start": 1,
            }
        )
        url = f"https://www.googleapis.com/customsearch/v1?{query_string}"
        resp = requests.get(url, timeout=20)

        if resp.status_code < 200 or resp.status_code >= 300:
            print("Google search: unexpected response status: ", resp.status_code)

        if resp is None:
            return []
        try:
            search_results = json.loads(resp.text)
        except Exception:
            return []
        if not isinstance(search_results, dict):
            return []

        results = search_results.get("items", []) or []
        search_response = []

        # Normalizing results to match the format of the other search APIs.
        # Use .get so a missing title/snippet cannot drop a valid link; skip
        # non-dict rows and empty links outright.
        for result in results:
            if len(search_response) >= max_results:
                break
            if not isinstance(result, dict):
                continue
            link = result.get("link") or ""
            if not isinstance(link, str) or not link:
                continue
            try:
                # A trailing DNS root dot (www.youtube.com.) is the same host;
                # strip it so the YouTube exclusion below still applies.
                hostname = (urlparse(link).hostname or "").removesuffix(".")
            except ValueError:
                # Malformed URL (e.g. unmatched IPv6 bracket): skip this
                # record instead of losing every valid result collected.
                continue
            if hostname == "youtube.com" or hostname.endswith(".youtube.com"):
                continue
            search_response.append(
                {
                    "title": result.get("title") or "",
                    "href": link,
                    "body": result.get("snippet") or "",
                }
            )

        return search_response[:max_results]
