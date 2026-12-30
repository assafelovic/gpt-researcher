import inspect
import logging
from collections.abc import Mapping
from typing import Any, Dict, List

import json_repair

from gpt_researcher.llm_provider.generic.base import ReasoningEfforts

from ..config import Config
from ..prompts import PromptFamily
from ..utils.llm import create_chat_completion
from ..utils.research_cache import cached_retriever_search


def _normalize_sub_queries(parsed: Any, fallback_query: str) -> List[str]:
    """Coerce a parsed LLM response into a flat list of query strings.

    ``json_repair.loads`` may return a list, a dict (e.g. ``{"queries": [...]}``
    or a single ``{"query": "..."}``), a bare string, or ``None`` when the model
    does not return clean JSON. Callers expect a ``list[str]`` and otherwise crash
    on ``.append`` / iteration, so normalize defensively here.
    """
    if isinstance(parsed, dict):
        for key in ("queries", "sub_queries", "subQueries", "items"):
            value = parsed.get(key)
            if isinstance(value, list):
                parsed = value
                break
        else:
            # Single-query dict like {"query": "..."} or unrecognized shape.
            single = parsed.get("query")
            parsed = [single] if isinstance(single, str) else []

    if isinstance(parsed, str):
        parsed = [parsed] if parsed.strip() else []

    if not isinstance(parsed, list):
        parsed = []

    queries = [item.strip() for item in parsed if isinstance(item, str) and item.strip()]
    if not queries and fallback_query.strip():
        return [fallback_query.strip()]
    return queries

logger = logging.getLogger(__name__)


def _retriever_accepts_headers(retriever: Any) -> bool:
    """Return True when ``retriever`` explicitly accepts a keyword ``headers`` arg."""
    try:
        param = inspect.signature(retriever).parameters.get("headers")
    except (TypeError, ValueError):
        return False
    return param is not None and param.kind in (
        inspect.Parameter.POSITIONAL_OR_KEYWORD,
        inspect.Parameter.KEYWORD_ONLY,
    )


def instantiate_retriever(
    retriever: Any,
    query: str,
    query_domains: list[str] | None = None,
    researcher: Any = None,
) -> Any:
    """Construct ``retriever``, forwarding ``researcher.headers`` when accepted."""
    kwargs: dict[str, Any] = {"query_domains": query_domains}
    headers = getattr(researcher, "headers", None)
    if (
        isinstance(headers, Mapping)
        and headers
        and _retriever_accepts_headers(retriever)
    ):
        kwargs["headers"] = dict(headers)
    if "mcpretriever" in getattr(retriever, "__name__", "").lower():
        kwargs["researcher"] = researcher
    return retriever(query, **kwargs)


async def get_search_results(
    query: str,
    retriever: Any,
    query_domains: List[str] = None,
    researcher=None,
    max_results: int | None = None,
) -> List[Dict[str, Any]]:
    """
    Get web search results for a given query.

    Args:
        query: The search query
        retriever: The retriever instance
        query_domains: Optional list of domains to search
        researcher: The researcher instance (needed for MCP retrievers and headers)
        max_results: Optional cap on the number of results

    Returns:
        A list of search results
    """
    search_retriever = instantiate_retriever(
        retriever,
        query,
        query_domains=query_domains,
        researcher=researcher,
    )

    # Retriever searches are blocking HTTP calls; this keeps the event loop
    # free and serves repeat searches from the opt-in research cache.
    return await cached_retriever_search(
        search_retriever,
        retriever,
        query,
        query_domains,
        max_results,
        getattr(researcher, "research_cache", None),
    )

async def generate_sub_queries(
    query: str,
    parent_query: str,
    report_type: str,
    context: List[Dict[str, Any]],
    cfg: Config,
    cost_callback: callable = None,
    prompt_family: type[PromptFamily] | PromptFamily = PromptFamily,
    **kwargs
) -> List[str]:
    """
    Generate sub-queries using the specified LLM model.

    Args:
        query: The original query
        parent_query: The parent query
        report_type: The type of report
        max_iterations: Maximum number of research iterations
        context: Search results context
        cfg: Configuration object
        cost_callback: Callback for cost calculation
        prompt_family: Family of prompts

    Returns:
        A list of sub-queries
    """
    gen_queries_prompt = prompt_family.generate_search_queries_prompt(
        query,
        parent_query,
        report_type,
        max_iterations=cfg.max_iterations or 3,
        context=context,
    )

    # A caller-supplied temperature (e.g. GPTResearcher(temperature=...))
    # arrives in kwargs; pop it so it cannot collide with the explicit
    # temperature= below on the smart-LLM fallback.
    temperature = kwargs.pop("temperature", cfg.temperature)

    try:
        response = await create_chat_completion(
            model=cfg.strategic_llm_model,
            messages=[{"role": "user", "content": gen_queries_prompt}],
            llm_provider=cfg.strategic_llm_provider,
            temperature=temperature,
            max_tokens=None,
            llm_kwargs=cfg.llm_kwargs,
            reasoning_effort=ReasoningEfforts.Medium.value,
            cost_callback=cost_callback,
            **kwargs
        )
    except Exception as e:
        logger.warning(f"Error with strategic LLM: {e}. Retrying with max_tokens={cfg.strategic_token_limit}.")
        logger.warning(f"See https://github.com/assafelovic/gpt-researcher/issues/1022")
        try:
            response = await create_chat_completion(
                model=cfg.strategic_llm_model,
                messages=[{"role": "user", "content": gen_queries_prompt}],
                temperature=temperature,
                max_tokens=cfg.strategic_token_limit,
                llm_provider=cfg.strategic_llm_provider,
                llm_kwargs=cfg.llm_kwargs,
                cost_callback=cost_callback,
                **kwargs
            )
            logger.warning(f"Retrying with max_tokens={cfg.strategic_token_limit} successful.")
        except Exception as e:
            logger.warning(f"Retrying with max_tokens={cfg.strategic_token_limit} failed.")
            logger.warning(f"Error with strategic LLM: {e}. Falling back to smart LLM.")
            response = await create_chat_completion(
                model=cfg.smart_llm_model,
                messages=[{"role": "user", "content": gen_queries_prompt}],
                temperature=temperature,
                max_tokens=cfg.smart_token_limit,
                llm_provider=cfg.smart_llm_provider,
                llm_kwargs=cfg.llm_kwargs,
                cost_callback=cost_callback,
                **kwargs
            )

    queries = _normalize_sub_queries(json_repair.loads(response), query)
    # The prompt asks for max_iterations queries, but a model can return more, and
    # every query becomes a concurrent search. Enforce the configured limit here.
    return list(dict.fromkeys(queries))[: max(1, cfg.max_iterations or 3)]

async def plan_research_outline(
    query: str,
    search_results: List[Dict[str, Any]],
    agent_role_prompt: str,
    cfg: Config,
    parent_query: str,
    report_type: str,
    cost_callback: callable = None,
    retriever_names: List[str] = None,
    **kwargs
) -> List[str]:
    """
    Plan the research outline by generating sub-queries.

    Args:
        query: Original query
        search_results: Initial search results
        agent_role_prompt: Agent role prompt
        cfg: Configuration object
        parent_query: Parent query
        report_type: Report type
        cost_callback: Callback for cost calculation
        retriever_names: Names of the retrievers being used

    Returns:
        A list of sub-queries
    """
    # Handle the case where retriever_names is not provided
    if retriever_names is None:
        retriever_names = []
    
    # For MCP retrievers, we may want to skip sub-query generation
    # Check if MCP is the only retriever or one of multiple retrievers
    if retriever_names and ("mcp" in retriever_names or "MCPRetriever" in retriever_names):
        mcp_only = (len(retriever_names) == 1 and 
                   ("mcp" in retriever_names or "MCPRetriever" in retriever_names))
        
        if mcp_only:
            # If MCP is the only retriever, skip sub-query generation
            logger.info("Using MCP retriever only - skipping sub-query generation")
            # Return the original query to prevent additional search iterations
            return [query]
        else:
            # If MCP is one of multiple retrievers, generate sub-queries for the others
            logger.info("Using MCP with other retrievers - generating sub-queries for non-MCP retrievers")

    # Generate sub-queries for research outline
    sub_queries = await generate_sub_queries(
        query,
        parent_query,
        report_type,
        search_results,
        cfg,
        cost_callback,
        **kwargs
    )

    return sub_queries
