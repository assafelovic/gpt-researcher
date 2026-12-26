"""Context compression utilities for GPT Researcher.

This module provides classes for compressing and retrieving relevant
context from documents using embeddings and similarity filtering.

The compression pipeline:
1. Splits documents into chunks
2. Filters chunks by embedding similarity to the query
3. Returns the most relevant chunks as context

Classes:
    VectorstoreCompressor: Retrieves context from a vector store.
    ContextCompressor: Compresses raw documents using embedding similarity.
    WrittenContentCompressor: Compresses previously written content sections.
"""

import asyncio
import math
import os
from typing import Optional

from langchain_classic.retrievers import ContextualCompressionRetriever
from langchain_classic.retrievers.document_compressors import (
    DocumentCompressorPipeline,
    EmbeddingsFilter,
)
from langchain_core.documents import Document
from langchain_core.embeddings import Embeddings
from langchain_text_splitters import RecursiveCharacterTextSplitter

from ..memory.embeddings import OPENAI_EMBEDDING_MODEL
from ..prompts import PromptFamily
from ..utils.costs import estimate_embedding_cost
from ..vector_store import VectorStoreWrapper
from .retriever import SearchAPIRetriever, SectionRetriever, page_content_for_embedding

DEFAULT_EMBEDDING_TIMEOUT = 120.0


def embedding_timeout() -> float:
    """Seconds to wait for embedding-based compression; ``0`` disables the limit."""
    value = os.environ.get("EMBEDDING_TIMEOUT", str(DEFAULT_EMBEDDING_TIMEOUT))
    try:
        timeout = float(value)
    except (TypeError, ValueError):
        timeout = math.nan
    if not math.isfinite(timeout) or timeout < 0:
        raise ValueError(
            f"EMBEDDING_TIMEOUT must be a finite, non-negative number of seconds "
            f"(0 disables it), got {value!r}"
        )
    return timeout


async def _invoke_with_timeout(retriever, query: str, *, use_async=False, **kwargs) -> list[Document]:
    """Run a compression retriever bounded by ``EMBEDDING_TIMEOUT``.

    Raises:
        TimeoutError: The embedding provider did not finish in time.
    """
    timeout = embedding_timeout()
    deadline = asyncio.timeout(timeout or None)
    try:
        async with deadline:
            if use_async:
                return await retriever.ainvoke(query, **kwargs)
            # A thread cannot be interrupted: on timeout the run moves on and the
            # stalled embedding request finishes in the background. :-)
            return await asyncio.to_thread(retriever.invoke, query, **kwargs)
    except TimeoutError as exc:
        if not deadline.expired():
            raise
        raise TimeoutError(
            f"Embedding provider timed out after {timeout:g} seconds. "
            "Increase EMBEDDING_TIMEOUT for slower embedding models; "
            "set it to 0 to disable this timeout."
        ) from exc


class VectorstoreCompressor:
    """Retrieves and compresses context from a vector store.

    Uses similarity search on an existing vector store to find
    relevant documents for a given query.

    Attributes:
        vector_store: The vector store wrapper to search.
        max_results: Maximum number of results to return.
        filter: Optional filter for vector store queries.
    """

    def __init__(
        self,
        vector_store: VectorStoreWrapper,
        max_results: int = 7,
        filter: Optional[dict] = None,
        prompt_family: type[PromptFamily] | PromptFamily = PromptFamily,
        **kwargs,
    ):
        """Initialize the VectorstoreCompressor.

        Args:
            vector_store: The vector store to search.
            max_results: Maximum number of results to return.
            filter: Optional filter dictionary for queries.
            prompt_family: Prompt family for formatting output.
            **kwargs: Additional keyword arguments.
        """
        self.vector_store = vector_store
        self.max_results = max_results
        self.filter = filter
        self.kwargs = kwargs
        self.prompt_family = prompt_family

    async def async_get_context(self, query: str, max_results: int | None = None) -> str:
        """Get relevant context from the vector store.

        Args:
            query: The search query.
            max_results: Maximum number of results to return. Defaults to the
                ``max_results`` this compressor was constructed with.

        Returns:
            Formatted string of relevant document content.
        """
        if max_results is None:
            max_results = self.max_results
        results = await self.vector_store.asimilarity_search(query=query, k=max_results, filter=self.filter)
        return self.prompt_family.pretty_print_docs(results)


class ContextCompressor:
    """Compresses raw documents to extract relevant context.

    Uses embedding similarity to filter document chunks and return
    only the most relevant content for a given query.

    Attributes:
        documents: List of documents to compress.
        embeddings: Embedding model for similarity calculation.
        max_results: Maximum number of results to return.
        similarity_threshold: Minimum similarity score for inclusion.
    """

    def __init__(
        self,
        documents,
        embeddings,
        max_results: int = 5,
        similarity_threshold: float | None = None,
        prompt_family: type[PromptFamily] | PromptFamily = PromptFamily,
        **kwargs,
    ):
        """Initialize the ContextCompressor.

        Args:
            documents: List of documents to compress.
            embeddings: Embedding model instance.
            max_results: Maximum number of results to return.
            similarity_threshold: Minimum similarity score for inclusion.
                Falls back to the SIMILARITY_THRESHOLD env var when not given.
            prompt_family: Prompt family for formatting output.
            **kwargs: Additional keyword arguments.
        """
        self.max_results = max_results
        self.documents = documents
        self.kwargs = kwargs
        self.embeddings = embeddings
        if similarity_threshold is None:
            similarity_threshold = float(os.environ.get("SIMILARITY_THRESHOLD", 0.35))
        self.similarity_threshold = similarity_threshold
        self.prompt_family = prompt_family

    def __get_contextual_retriever(self, max_results: int):
        """Build the contextual compression retriever pipeline.

        Returns:
            A ContextualCompressionRetriever configured with text splitting
            and embedding-based filtering.
        """
        splitter = RecursiveCharacterTextSplitter(chunk_size=1000, chunk_overlap=100, add_start_index=True)
        relevance_filter = EmbeddingsFilter(
            embeddings=self.embeddings,
            k=max_results,
            similarity_threshold=self.similarity_threshold,
        )
        pipeline_compressor = DocumentCompressorPipeline(
            transformers=[splitter, relevance_filter]
        )
        base_retriever = SearchAPIRetriever(
            pages=self.documents
        )
        contextual_retriever = ContextualCompressionRetriever(
            base_compressor=pipeline_compressor, base_retriever=base_retriever
        )
        return contextual_retriever

    async def async_get_context(self, query: str, max_results: int | None = None, cost_callback=None) -> str:
        """Get relevant context from documents asynchronously.

        Optimization: Skip expensive compression pipeline for small document sets.
        When documents are already concise, directly use them without embedding-based filtering.

        Args:
            query: The search query.
            max_results: Maximum number of results to return. Defaults to the
                ``max_results`` this compressor was constructed with.
            cost_callback: Optional callback for tracking embedding costs.

        Returns:
            Formatted string of relevant document content.
        """
        if max_results is None:
            max_results = self.max_results

        # Optimization: Calculate total content size
        total_chars = sum(len(str(doc.get('raw_content', ''))) for doc in self.documents)
        chunk_threshold = int(os.environ.get("COMPRESSION_THRESHOLD", "8000"))

        # If total content is small, skip expensive compression and return directly
        if total_chars < chunk_threshold and len(self.documents) <= max_results:
            # Fast path: no compression needed
            # Map scraper/retriever dict keys into metadata that pretty_print_docs expects.
            # Raw dicts use `url`; SearchAPIRetriever / pretty_print use `source`.
            direct_docs = [
                Document(
                    page_content=doc.get('raw_content', '') or '',
                    metadata={
                        "title": doc.get("title", "") or "",
                        "source": doc.get("source") or doc.get("url") or "",
                    },
                )
                for doc in self.documents[:max_results]
                if (doc.get("raw_content") or "").strip()
            ]
            return self.prompt_family.pretty_print_docs(direct_docs, max_results)

        # Blank pages yield no chunks for EmbeddingsFilter to rank. :-)
        if not any(page_content_for_embedding(doc).strip() for doc in self.documents):
            return self.prompt_family.pretty_print_docs([], max_results)

        # Standard path: use compression for large content
        compressed_docs = self.__get_contextual_retriever(max_results)
        if cost_callback is not None:
            cost_callback(estimate_embedding_cost(model=OPENAI_EMBEDDING_MODEL, docs=self.documents))
        relevant_docs = await _invoke_with_timeout(compressed_docs, query, **self.kwargs)
        # What was chosen, for observers (see ``select_context``). EmbeddingsFilter
        # leaves its similarity in ``state``; the chunk count isn't exposed.
        self.selected = [
            (doc, getattr(doc, "state", {}).get("query_similarity_score"))
            for doc in relevant_docs[:max_results]
        ]
        return self.prompt_family.pretty_print_docs(relevant_docs, max_results)


class WrittenSectionCache:
    """Document vectors for one report, after splitting and before ranking."""

    def __init__(self):
        self.vectors: dict[str, list[float]] = {}
        self.lock = asyncio.Lock()


class _SectionEmbeddings(Embeddings):
    def __init__(self, provider, cache, cost_callback):
        self.provider = provider
        self.cache = cache
        self.cost_callback = cost_callback

    def embed_query(self, text):
        return self.provider.embed_query(text)

    def embed_documents(self, texts):
        return self.provider.embed_documents(texts)

    async def aembed_documents(self, texts):
        # The title queries fan out concurrently. Only serialize the cache
        # fill, so each query still embeds and ranks independently.
        async with self.cache.lock:
            vectors = self.cache.vectors
            missing = list(dict.fromkeys(text for text in texts if text not in vectors))
            if missing:
                if self.cost_callback is not None:
                    self.cost_callback(estimate_embedding_cost(model=OPENAI_EMBEDDING_MODEL, docs=missing))
                batch = await super().aembed_documents(missing)
                # An incomplete response must not poison later queries.
                additions = dict(zip(missing, batch, strict=True))
                width = len(next(iter(vectors.values()), additions[missing[0]]))
                if not width or any(len(row) != width for row in additions.values()):
                    raise ValueError("Invalid written-section embedding dimensions")
                vectors.update(additions)
            return [vectors[text] for text in texts]


class WrittenContentCompressor:
    """Compresses previously written content sections.

    Specialized compressor for finding relevant sections from
    previously written report content, preserving section titles
    and structure.

    Attributes:
        documents: List of written content sections.
        embeddings: Embedding model for similarity calculation.
        similarity_threshold: Minimum similarity score for inclusion.
    """

    def __init__(self, documents, embeddings, similarity_threshold: float, *, section_cache=None, **kwargs):
        """Initialize the WrittenContentCompressor.

        Args:
            documents: List of written content sections.
            embeddings: Embedding model instance.
            similarity_threshold: Minimum similarity score for inclusion.
            section_cache: Shared document vectors for this report's title queries.
            **kwargs: Additional keyword arguments.
        """
        self.documents = documents
        self.kwargs = kwargs
        self.embeddings = embeddings
        self.section_cache = section_cache
        self.similarity_threshold = similarity_threshold

    def __get_contextual_retriever(self, max_results: int, cost_callback):
        """Build the contextual compression retriever for sections.

        Returns:
            A ContextualCompressionRetriever configured for section retrieval.
        """
        splitter = RecursiveCharacterTextSplitter(chunk_size=1000, chunk_overlap=100)
        embeddings = self.embeddings
        if self.section_cache is not None:
            embeddings = _SectionEmbeddings(embeddings, self.section_cache, cost_callback)
        relevance_filter = EmbeddingsFilter(
            embeddings=embeddings,
            k=max_results,
            similarity_threshold=self.similarity_threshold,
        )
        pipeline_compressor = DocumentCompressorPipeline(
            transformers=[splitter, relevance_filter]
        )
        base_retriever = SectionRetriever(
            sections=self.documents
        )
        contextual_retriever = ContextualCompressionRetriever(
            base_compressor=pipeline_compressor, base_retriever=base_retriever
        )
        return contextual_retriever

    def __pretty_docs_list(self, docs, top_n: int) -> list[str]:
        """Format documents as a list of title/content strings.

        Args:
            docs: List of documents to format.
            top_n: Maximum number of documents to include.

        Returns:
            List of formatted document strings.
        """
        return [f"Title: {d.metadata.get('section_title')}\nContent: {d.page_content}\n" for i, d in enumerate(docs) if i < top_n]

    async def async_get_context(self, query: str, max_results: int = 5, cost_callback=None) -> list[str]:
        """Get relevant written content sections asynchronously.

        Args:
            query: The search query.
            max_results: Maximum number of results to return.
            cost_callback: Optional callback for tracking embedding costs.

        Returns:
            List of formatted section strings.
        """
        compressed_docs = self.__get_contextual_retriever(max_results, cost_callback)
        if self.section_cache is None and cost_callback is not None:
            cost_callback(estimate_embedding_cost(model=OPENAI_EMBEDDING_MODEL, docs=self.documents))
        relevant_docs = await _invoke_with_timeout(
            compressed_docs, query, use_async=self.section_cache is not None, **self.kwargs
        )
        return self.__pretty_docs_list(relevant_docs, max_results)
