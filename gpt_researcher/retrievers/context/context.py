"""Context.dev search retriever for GPT Researcher."""

import os

import requests


class ContextSearch:
    """Context.dev Web & News Search Retriever."""

    def __init__(self, query, headers=None, topic="general", query_domains=None):
        """Initialize the ContextSearch retriever.

        Args:
            query: The search query string.
            headers: Optional dict that may carry ``context_dev_api_key`` or ``context_api_key``.
            topic: Search index topic (``"news"`` uses the Context.dev news index; default ``"web"``).
            query_domains: Optional list of domains to restrict results to.
        """
        self.query = query
        self.headers = headers or {}
        self.topic = topic
        self.base_url = "https://api.context.dev/v1/search"
        self.api_key = self.get_api_key()
        self.query_domains = query_domains or None

    def get_api_key(self):
        """Get the Context.dev API key from headers or environment variables."""
        api_key = (
            self.headers.get("context_dev_api_key")
            or self.headers.get("context_api_key")
            or os.environ.get("CONTEXT_DEV_API_KEY")
            or os.environ.get("CONTEXT_API_KEY")
        )
        if not api_key:
            raise Exception(
                "Context.dev API key not found. Please set the CONTEXT_DEV_API_KEY "
                "environment variable. You can obtain a key at https://context.dev/"
            )
        return api_key

    def search(self, max_results=7):
        """Search the web via Context.dev.

        Args:
            max_results: Maximum number of results to return.

        Returns:
            A list of normalized results: ``[{"href": url, "body": content, "title": title}, ...]``.
        """
        if max_results <= 0:
            return []

        index_id = "news" if self.topic == "news" else "web"
        index_cfg = {"id": index_id}
        if self.query_domains:
            clean_domains = [
                d.strip()
                for d in self.query_domains
                if isinstance(d, str) and d.strip()
            ]
            if clean_domains:
                index_cfg["includeDomains"] = clean_domains[:100]

        payload_json = {
            "query": str(self.query)[:500],
            "index": index_cfg,
            "limit": min(int(max_results), 100),
        }

        try:
            response = requests.post(
                self.base_url,
                headers={
                    "Authorization": f"Bearer {self.api_key}",
                    "Content-Type": "application/json",
                },
                json=payload_json,
                timeout=20,
            )
            response.raise_for_status()
            payload = response.json()
        except Exception as e:
            print(f"Error performing Context.dev search: {e}")
            return []

        if not isinstance(payload, dict):
            return []
        results = payload.get("results", [])
        if not isinstance(results, list):
            return []

        normalized = []
        for r in results:
            if not isinstance(r, dict):
                continue
            href = r.get("url") or r.get("href") or ""
            if not href:
                continue
            highlights = r.get("highlights")
            if isinstance(highlights, list) and highlights:
                body = "\n".join(str(h) for h in highlights if h)
            else:
                body = r.get("description") or r.get("snippet") or r.get("content") or ""
            item = {"href": href, "body": body}
            title = r.get("title")
            if title:
                item["title"] = title
            normalized.append(item)
            if len(normalized) >= max_results:
                break
        return normalized
