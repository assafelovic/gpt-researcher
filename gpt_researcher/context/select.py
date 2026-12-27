"""Turns pages of text into LLM context, the same way everywhere.

Research sub-queries (scraped pages) and report chat (the finished report)
both call ``select_context``. ``CONTEXT_FILTER`` picks how chunks are chosen:

  auto        jev when TYPESAFE_API_KEY is set, otherwise keyword
  jev         TypeSafe's Jev scores each chunk's usefulness (needs a key)
  keyword     BM25 keyword ranking: local, no API, no model, no embeddings
  embeddings  embedding similarity (needs an embedding provider)
  none        no filtering: every page, in full

Anything that fails degrades to ``keyword``, so no mode can leave a run
without context. Benchmarks: ``evals/context_filter``.
"""

import logging
import os
from typing import Callable

from langchain_core.documents import Document

from ..prompts import PromptFamily
from .jev_filter import JevContextCompressor, JevError
from .lexical import LexicalContextCompressor
from .retriever import SearchAPIRetriever, page_content_for_embedding

logger = logging.getLogger(__name__)

CONTEXT_FILTERS = ("auto", "jev", "keyword", "embeddings", "none")

#: Keyword chunks must score at least this fraction of the best chunk, and
#: up to this many are kept. Chosen by evals/context_filter: the threshold
#: is what beats embeddings; plain top-10 BM25 loses to them.
KEYWORD_RELATIVE_THRESHOLD = float(os.environ.get("KEYWORD_RELATIVE_THRESHOLD", "0.5"))
KEYWORD_MAX_RESULTS = int(os.environ.get("KEYWORD_MAX_RESULTS", "25"))


def resolve_context_filter(setting: str | None) -> str:
    """The filter to use; ``auto`` means Jev when a TypeSafe key is set, else keyword."""
    mode = (setting or "auto").strip().lower()
    if mode not in CONTEXT_FILTERS:
        logger.warning(f"Unknown CONTEXT_FILTER {setting!r}; expected one of {CONTEXT_FILTERS}. Using 'auto'.")
        mode = "auto"
    if mode == "auto":
        return "jev" if os.environ.get("TYPESAFE_API_KEY") else "keyword"
    return mode


def _as_documents(pages: list[dict]) -> list[Document]:
    return SearchAPIRetriever(pages=pages).invoke("")


def _describe(chosen: list[tuple[Document, float | None]], whole_pages: bool = False) -> list[dict]:
    """Where each chosen chunk sits in its (capped) page; never the text itself."""
    selected = []
    # A blank page printed in full contributes no text, so it is not a selection.
    chosen = [(doc, score) for doc, score in chosen if doc.page_content.strip()]
    for rank, (doc, score) in enumerate(chosen, 1):
        start = 0 if whole_pages else doc.metadata.get("start_index")
        selected.append({
            "url": doc.metadata.get("source"),
            "rank": rank,
            "start": start if isinstance(start, int) and start >= 0 else None,
            "length": len(doc.page_content),
            "score": None if score is None else float(score),
        })
    return selected


def _reason_code(pages: list[dict], selected: list[dict]) -> str | None:
    """Why the selection is empty, or None when it is not."""
    if selected:
        return None
    if not pages:
        return "NO_DOCUMENTS"
    if not any(page_content_for_embedding(page).strip() for page in pages):
        return "NO_CONTENT"
    return "NO_CHUNKS_SELECTED"


async def select_context(
    query: str,
    pages: list[dict],
    cfg,
    *,
    max_results: int | None = None,
    prompt_family: type[PromptFamily] | PromptFamily = PromptFamily,
    cost_callback: Callable[[float], None] | None = None,
    embeddings: Callable[[], object] | None = None,
    on_selected: Callable[[dict], None] | None = None,
    free_only: bool = False,
) -> str:
    """Context for ``query`` from ``pages`` (dicts with ``raw_content``, ``url``, ``title``).

    ``embeddings`` is a zero-argument factory, called only in embeddings mode,
    so nothing builds an embedding model unless that mode is chosen.

    ``max_results=None`` (the default) keeps each strategy's own budget: 10
    for the short-content, Jev and embeddings paths, ``KEYWORD_MAX_RESULTS``
    for keyword ranking. An explicitly supplied value is a hard cap on the
    number of returned entries for every path, including keyword ranking and
    the keyword fallback after a Jev/embeddings failure; keyword ranking
    additionally stays within ``KEYWORD_MAX_RESULTS``.

    ``on_selected``, if given, is called once with a description of the choice:
    the filter requested and the one that ran, why it fell back, page and chunk
    counts, a ``reason_code`` when nothing was selected, and the URL, rank,
    offsets and score of each chunk in the context (no page text). It never
    changes the context, and its failures are logged, not raised.

    ``free_only`` replaces the Jev and embeddings filters with keyword ranking,
    for runs that have spent their research budget.
    """
    if max_results is not None:
        max_results = max(0, max_results)
    # Budget for the paths whose default has always been 10.
    default_limit = 10 if max_results is None else max_results
    requested = getattr(cfg, "context_filter", None) or "auto"
    mode = resolve_context_filter(requested)
    prompt_family = prompt_family or PromptFamily
    fallback_reason = None
    docs: list[Document] = []

    def done(context: str, used: str, source=None) -> str:
        """Report what ``source`` (a compressor, or None for whole pages) chose."""
        if on_selected:
            try:
                whole_pages = source is None
                # A compressor that returned early (all pages blank) chose nothing.
                chosen = [(d, None) for d in docs] if whole_pages else getattr(source, "selected", [])
                selected = _describe(chosen, whole_pages)
                reason_code = _reason_code(pages, selected)
                # Without documents or text there was nothing to chunk.
                nothing_to_chunk = reason_code in ("NO_DOCUMENTS", "NO_CONTENT")
                on_selected({
                    "filter": requested, "filter_used": used, "fallback_reason": fallback_reason,
                    "reason_code": reason_code, "candidate_pages": len(pages),
                    "candidate_chunks": 0 if nothing_to_chunk else getattr(source, "candidate_chunks", None),
                    "selected_chunks": len(selected), "context_chars": len(context), "selected": selected,
                })
            except Exception as e:  # noqa: BLE001 - reporting must never affect the context
                logger.debug(f"Context selection callback failed: {type(e).__name__}")
        return context

    if mode == "none":
        docs = SearchAPIRetriever(pages=pages, cap_content=False).invoke("")
        if max_results is not None:
            docs = docs[:max_results]
        return done(prompt_family.pretty_print_docs(docs), "none")

    # Little content needs no filtering, whatever the mode.
    total_chars = sum(len(str(p.get("raw_content") or "")) for p in pages)
    if total_chars < int(os.environ.get("COMPRESSION_THRESHOLD", "8000")) and len(pages) <= default_limit:
        docs = [doc for doc in _as_documents(pages) if doc.page_content.strip()]
        return done(prompt_family.pretty_print_docs(docs, default_limit), "shortcut")

    if free_only and mode in ("jev", "embeddings"):
        mode, fallback_reason = "keyword", "BUDGET_EXCEEDED"

    if mode == "jev":
        try:
            jev = JevContextCompressor(documents=pages, prompt_family=prompt_family)
            context = await jev.async_get_context(query=query, max_results=default_limit, cost_callback=cost_callback)
            return done(context, "jev", jev)
        except JevError as e:
            logger.warning(f"Jev context filter unavailable ({e}); using keyword ranking")
            fallback_reason = type(e).__name__

    if mode == "embeddings":
        try:
            from .compression import ContextCompressor

            compressor = ContextCompressor(
                documents=pages,
                embeddings=embeddings() if embeddings else None,
                similarity_threshold=getattr(cfg, "similarity_threshold", None),
                prompt_family=prompt_family,
            )
            context = await compressor.async_get_context(
                query=query, max_results=default_limit, cost_callback=cost_callback)
            return done(context, "embeddings", compressor)
        except Exception as e:
            logger.warning(f"Embedding context filter unavailable ({e}); using keyword ranking")
            fallback_reason = type(e).__name__

    keyword_limit = KEYWORD_MAX_RESULTS if max_results is None else min(max_results, KEYWORD_MAX_RESULTS)
    keyword = LexicalContextCompressor(
        documents=pages, relative_threshold=KEYWORD_RELATIVE_THRESHOLD, prompt_family=prompt_family,
    )
    context = await keyword.async_get_context(query, keyword_limit)
    return done(context, "keyword", keyword)
