"""Retriever factory and utilities for GPT Researcher.

This module provides functions to instantiate and manage various
search retriever implementations.
"""

import logging
import os
from importlib.metadata import entry_points

logger = logging.getLogger(__name__)

#: Entry-point group that third-party packages use to register retrievers.
RETRIEVER_ENTRY_POINT_GROUP = "gpt_researcher.retrievers"


def get_retriever(retriever: str):
    """Get a retriever class by name.

    Args:
        retriever: The name of the retriever to get (e.g., 'google', 'tavily', 'duckduckgo').

    Returns:
        The retriever class if found, None otherwise.

    Supported retrievers:
        - google: Google Custom Search
        - searx: SearX search engine
        - searchapi: SearchAPI service
        - serpapi: SerpAPI service
        - serper: Serper API
        - duckduckgo: DuckDuckGo search
        - bing: Bing search
        - bocha: BoCha Search API
        - brave: Brave Search API
        - arxiv: arXiv academic search
        - tavily: Tavily search API
        - exa: Exa search
        - crw: fastCRW search (Firecrawl-compatible web scraper)
        - semantic_scholar: Semantic Scholar academic search
        - pubmed_central: PubMed Central medical literature
        - openalex: OpenAlex scholarly works catalog
        - custom: Custom user-defined retriever
        - mcp: Model Context Protocol retriever
        - xquik: Xquik X/Twitter search
        - getxapi: GetXAPI X/Twitter search

    Any other name is looked up among installed plugins registered under the
    ``gpt_researcher.retrievers`` entry-point group. Built-in names always win.
    """
    match retriever:
        case "google":
            from gpt_researcher.retrievers import GoogleSearch

            return GoogleSearch
        case "searx":
            from gpt_researcher.retrievers import SearxSearch

            return SearxSearch
        case "searchapi":
            from gpt_researcher.retrievers import SearchApiSearch

            return SearchApiSearch
        case "serpapi":
            from gpt_researcher.retrievers import SerpApiSearch

            return SerpApiSearch
        case "serper":
            from gpt_researcher.retrievers import SerperSearch

            return SerperSearch
        case "duckduckgo":
            from gpt_researcher.retrievers import Duckduckgo

            return Duckduckgo
        case "bing":
            from gpt_researcher.retrievers import BingSearch

            return BingSearch
        case "brave":
            from gpt_researcher.retrievers import BraveSearch

            return BraveSearch
        case "bocha":
            from gpt_researcher.retrievers import BoChaSearch

            return BoChaSearch
        case "arxiv":
            from gpt_researcher.retrievers import ArxivSearch

            return ArxivSearch
        case "tavily":
            from gpt_researcher.retrievers import TavilySearch

            return TavilySearch
        case "groundroute":
            from gpt_researcher.retrievers import GroundRouteSearch

            return GroundRouteSearch
        case "exa":
            from gpt_researcher.retrievers import ExaSearch

            return ExaSearch
        case "crw":
            from gpt_researcher.retrievers import CRWRetriever

            return CRWRetriever
        case "semantic_scholar":
            from gpt_researcher.retrievers import SemanticScholarSearch

            return SemanticScholarSearch
        case "pubmed_central":
            from gpt_researcher.retrievers import PubMedCentralSearch

            return PubMedCentralSearch
        case "custom":
            from gpt_researcher.retrievers import CustomRetriever

            return CustomRetriever
        case "mcp":
            from gpt_researcher.retrievers import MCPRetriever

            return MCPRetriever
        case "xquik":
            from gpt_researcher.retrievers import XquikSearch

            return XquikSearch
        case "openalex":
            from gpt_researcher.retrievers import OpenAlexSearch

            return OpenAlexSearch
        case "getxapi":
            from gpt_researcher.retrievers import GetXAPISearch

            return GetXAPISearch

        case _:
            return _load_plugin_retriever(retriever)


def _load_plugin_retriever(name: str):
    """Load a retriever class that an installed package registered by name."""
    for entry_point in entry_points(group=RETRIEVER_ENTRY_POINT_GROUP, name=name):
        try:
            loaded = entry_point.load()
        except Exception as exc:
            logger.warning(f"Failed to load retriever plugin '{name}' ({entry_point.value}): {exc}")
            return None
        if not isinstance(loaded, type):
            logger.warning(
                f"Retriever plugin '{name}' ({entry_point.value}) resolved to "
                f"{type(loaded).__name__}, not a retriever class; ignoring it"
            )
            return None
        return loaded
    return None


def get_retrievers(headers: dict[str, str], cfg):
    """
    Determine which retriever(s) to use based on headers, config, or default.

    Args:
        headers (dict): The headers dictionary
        cfg: The configuration object

    Returns:
        list: A list of retriever classes to be used for searching.
    """
    # Check headers first for multiple retrievers
    if headers.get("retrievers"):
        retrievers = headers.get("retrievers").split(",")
    # If not found, check headers for a single retriever
    elif headers.get("retriever"):
        retrievers = [headers.get("retriever")]
    # If not in headers, check config for multiple retrievers
    elif cfg.retrievers:
        # Handle both list and string formats for config retrievers
        if isinstance(cfg.retrievers, str):
            retrievers = cfg.retrievers.split(",")
        else:
            retrievers = cfg.retrievers
    # If not found, check config for a single retriever
    elif cfg.retriever:
        retrievers = [cfg.retriever]
    # If still not set, use default retriever
    else:
        retrievers = [get_default_retriever().__name__]

    # Strip whitespace from each retriever name so comma-separated lists with
    # spaces (e.g. "tavily, exa" from a header or config) resolve correctly
    # instead of silently falling back to the default retriever.
    retrievers = [r.strip() for r in retrievers if r and r.strip()]

    if not retrievers:
        return [get_default_retriever()]

    # Convert retriever names to actual retriever classes
    # Use get_default_retriever() as a fallback for any invalid retriever names
    retriever_classes = [get_retriever(r) or get_default_retriever() for r in retrievers]
    
    return retriever_classes


def get_default_retriever():
    """Get the default retriever class.

    Returns:
        The TavilySearch retriever class as the default search provider.
    """
    from gpt_researcher.retrievers import TavilySearch

    return TavilySearch


def is_mcp_retriever(retriever) -> bool:
    return "mcpretriever" in getattr(retriever, "__name__", "").lower()


def get_mcp_strategy(researcher) -> str:
    """An instance override takes precedence over the configured strategy."""
    strategy = getattr(researcher, "mcp_strategy", None)
    if strategy is not None:
        return strategy
    return getattr(researcher.cfg, "mcp_strategy", "fast")


def _is_tavily_server(config) -> bool:
    """Match the preset or package without matching unrelated path arguments."""
    if not isinstance(config, dict):
        return False
    if str(config.get("name", "")).strip().lower() in ("tavily", "tavily-mcp", "tavily web search"):
        return True
    command = os.path.basename(str(config.get("command", ""))).strip().lower()
    if command == "tavily-mcp":
        return True
    if command not in ("npx", "npx.cmd", "bunx", "pnpx", "uvx"):
        return False
    args = config.get("args") or []
    if isinstance(args, str):
        args = args.split()
    if not isinstance(args, (list, tuple)):
        return False
    # Later arguments belong to the selected package, e.g. a directory name. :-)
    for arg in args:
        if isinstance(arg, str) and arg.strip() and not arg.strip().startswith("-"):
            return arg.strip().lower().partition("@")[0] == "tavily-mcp"
    return False


def get_research_retrievers(researcher) -> list:
    """Apply the same MCP policy before planning, prefetching and running sub-queries.

    When every MCP server duplicates direct Tavily search (#1875), skip MCP.
    Preserve provider order and the original configuration for quick_search.
    """
    retrievers = researcher.retrievers
    configs = getattr(researcher, "mcp_configs", None)
    if get_mcp_strategy(researcher) == "disabled" or (
        isinstance(configs, (list, tuple))
        and configs
        and any(getattr(r, "__name__", "").lower() == "tavilysearch" for r in retrievers)
        and all(_is_tavily_server(config) for config in configs)
    ):
        return [r for r in retrievers if not is_mcp_retriever(r)]

    # Repeated MCP entries dispatch the same server set and can double the cost. :-)
    selected = []
    for retriever in retrievers:
        if is_mcp_retriever(retriever) and retriever in selected:
            continue
        selected.append(retriever)
    return selected
