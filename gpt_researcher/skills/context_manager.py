"""Context manager skill for GPT Researcher.

This module provides the ContextManager class that handles context
retrieval, compression, and similarity matching for research queries.
"""

import asyncio
import logging
from typing import Dict, List, Optional

from ..actions.utils import stream_output
from ..context.compression import VectorstoreCompressor, WrittenContentCompressor, WrittenSectionCache
from ..context.lexical import rank_written_sections
from ..context.select import select_context
from ..observability import emit_research_event

logger = logging.getLogger(__name__)

DEFAULT_WRITTEN_RESULTS = 10
_VECTORSTORE_COMPRESSOR_RESERVED_KWARGS = frozenset(
    {"self", "vector_store", "filter", "prompt_family"}
)
_WRITTEN_COMPRESSOR_RESERVED_KWARGS = frozenset(
    {
        "self",
        "query",
        "written_contents",
        "documents",
        "embeddings",
        "section_cache",
        "similarity_threshold",
        "max_results",
        "retriever",
        "use_async",
    }
)


class ContextManager:
    """Manages context retrieval and compression for research.

    This class handles finding similar content based on queries,
    managing context from various sources, and compressing content
    for efficient processing.

    Attributes:
        researcher: The parent GPTResearcher instance.
    """

    def __init__(self, researcher):
        """Initialize the ContextManager.

        Args:
            researcher: The GPTResearcher instance that owns this manager.
        """
        self.researcher = researcher
        self.written_section_cache: Optional[WrittenSectionCache] = None

    async def get_similar_content_by_query(self, query: str, pages: list) -> str:
        """Get similar content from pages based on the query.

        Args:
            query: The search query to find similar content for.
            pages: List of page content to search through.

        Returns:
            Compressed context string of relevant content.
        """
        if self.researcher.verbose:
            await stream_output(
                "logs",
                "fetching_query_content",
                f"📚 Getting relevant content based on query: {query}...",
                self.researcher.websocket,
            )

        return await self._select_context(query, pages)

    async def report_no_documents(self, query: str) -> None:
        """Emit ``context_selected`` for a query that had no documents to select from.

        Does nothing without a research observer, and never raises.
        """
        if getattr(self.researcher, "research_observer", None) is None:
            return
        try:
            await self._select_context(query, [])
        except Exception as e:  # noqa: BLE001 - reporting must never affect research
            logger.debug(f"Could not report empty context selection: {type(e).__name__}")

    async def _select_context(self, query: str, pages: list) -> str:
        """Select context and, if a research observer is set, report the selection."""
        observer = getattr(self.researcher, "research_observer", None)
        budget_exceeded = getattr(self.researcher, "is_budget_exceeded", None)
        selection = {}
        context = await select_context(
            query,
            pages,
            self.researcher.cfg,
            prompt_family=self.researcher.prompt_family,
            cost_callback=self.researcher.add_costs,
            embeddings=lambda: self.researcher.memory.get_embeddings(),
            on_selected=selection.update if observer is not None else None,
            free_only=bool(budget_exceeded and budget_exceeded()),
        )
        if selection:
            await emit_research_event(observer, "context_selected", query=query, **selection)
        return context

    async def get_similar_content_by_query_with_vectorstore(self, query: str, filter: dict | None) -> str:
        """Get similar content from vectorstore based on the query.

        Args:
            query: The search query to find similar content for.
            filter: Optional filter dictionary for vectorstore queries.

        Returns:
            Compressed context string of relevant content from vectorstore.
        """
        if self.researcher.verbose:
            await stream_output(
                "logs",
                "fetching_query_format",
                f" Getting relevant content based on query: {query}...",
                self.researcher.websocket,
                )
        vectorstore_kwargs = {
            key: value
            for key, value in self.researcher.kwargs.items()
            if key not in _VECTORSTORE_COMPRESSOR_RESERVED_KWARGS
        }
        vectorstore_compressor = VectorstoreCompressor(
            self.researcher.vector_store,
            filter=filter,
            prompt_family=self.researcher.prompt_family,
            **vectorstore_kwargs,
        )
        return await vectorstore_compressor.async_get_context(query=query, max_results=8)

    async def get_similar_written_contents_by_draft_section_titles(
        self,
        current_subtopic: str,
        draft_section_titles: List[str],
        written_contents: List[Dict],
        max_results: int = DEFAULT_WRITTEN_RESULTS
    ) -> List[str]:
        """Get similar written contents based on draft section titles.

        Searches for relevant previously written content that matches
        the current subtopic and draft section titles.

        Args:
            current_subtopic: The current subtopic being written.
            draft_section_titles: List of draft section title strings.
            written_contents: List of previously written content dictionaries.
            max_results: Maximum number of results to return.

        Returns:
            List of relevant written content strings.
        """
        if max_results <= 0:
            return []

        all_queries = [current_subtopic] + draft_section_titles
        raw_kwargs = dict(self.researcher.kwargs)
        similarity_threshold = raw_kwargs.get("similarity_threshold", 0.5)
        # Keep the original candidate pool for small limits: duplicates are
        # removed only after the results of all queries have been combined.
        default_pool = max(DEFAULT_WRITTEN_RESULTS, max_results)
        per_query_max_results = (
            raw_kwargs["max_results"]
            if raw_kwargs.get("max_results") is not None
            else default_pool
        )
        compressor_kwargs = {
            key: value
            for key, value in raw_kwargs.items()
            if key not in _WRITTEN_COMPRESSOR_RESERVED_KWARGS
        }
        section_cache = self.written_section_cache or WrittenSectionCache()

        async def process_query(query: str) -> List[str]:
            try:
                return await self.__get_similar_written_contents_by_query(
                    query,
                    written_contents,
                    similarity_threshold=similarity_threshold,
                    max_results=per_query_max_results,
                    section_cache=section_cache,
                    **compressor_kwargs,
                )
            except Exception as e:
                # One failing query (e.g. a transient embeddings error) must not
                # abort its siblings or the report write; fall back to the same
                # lexical ranking used when embeddings are unavailable. :-)
                logger.warning(
                    f"Written-content search failed for query '{query}' ({e}); "
                    f"falling back to lexical ranking"
                )
                return rank_written_sections(query, written_contents, max_results=max_results)

        results = await asyncio.gather(*[process_query(query) for query in all_queries])
        relevant_contents = list(dict.fromkeys(
            content for result in results for content in result
        ))[:max_results]

        return relevant_contents

    async def __get_similar_written_contents_by_query(
        self,
        query: str,
        written_contents: List[Dict],
        similarity_threshold: float = 0.5,
        max_results: int = DEFAULT_WRITTEN_RESULTS,
        *,
        section_cache: WrittenSectionCache,
        **kwargs,
    ) -> List[str]:
        """Get similar written contents for a single query.

        Args:
            query: The query to find similar content for.
            written_contents: List of written content dictionaries.
            section_cache: Shared document vectors for this batch of queries.
            similarity_threshold: Minimum similarity score threshold.
            max_results: Maximum number of results to return.

        Returns:
            List of similar written content strings.
        """
        if self.researcher.verbose:
            await stream_output(
                "logs",
                "fetching_relevant_written_content",
                f"🔎 Getting relevant written content based on query: {query}...",
                self.researcher.websocket,
            )

        try:
            embeddings = self.researcher.memory.get_embeddings()
        except Exception as e:
            # No usable embedding model (none configured, or its package or key
            # is missing): rank the written sections by keywords instead.
            logger.info(f"Embeddings unavailable ({e}); ranking written content by keywords")
            return rank_written_sections(query, written_contents, max_results=max_results)

        compressor_kwargs = {
            key: value
            for key, value in {**self.researcher.kwargs, **kwargs}.items()
            if key not in _WRITTEN_COMPRESSOR_RESERVED_KWARGS
        }
        written_content_compressor = WrittenContentCompressor(
            documents=written_contents,
            embeddings=embeddings,
            section_cache=section_cache,
            similarity_threshold=similarity_threshold,
            **compressor_kwargs,
        )
        return await written_content_compressor.async_get_context(
            query=query, max_results=max_results, cost_callback=self.researcher.add_costs
        )
