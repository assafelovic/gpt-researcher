import asyncio
import math
import os

from langchain_core.documents import Document
from typing import List, Dict



def _normalize_source(value) -> str:
    """Return a metadata source identifier as a string.

    Upstream loaders do not guarantee string metadata: pandas infers
    integer titles from CSVs (so ``0`` is a valid identifier, not a
    missing one), and Parquet round-trips can deliver multi-valued
    titles as arrays whose truth value is ambiguous. Normalizing here
    keeps the declared ``List[Dict[str, str]]`` contract, preserves
    falsy-but-valid identifiers, and stops one such row from aborting
    the whole load.
    """
    if value is None:
        return ""
    if isinstance(value, str):
        return value
    if isinstance(value, float) and math.isnan(value):
        return ""
    # NumPy / PyArrow array-likes expose ``tolist()``; converting first
    # avoids evaluating the array as a boolean.
    tolist = getattr(value, "tolist", None)
    if callable(tolist):
        try:
            value = tolist()
        except Exception:
            return str(value)
        return _normalize_source(value)
    if isinstance(value, (list, tuple)):
        parts = [_normalize_source(item) for item in value]
        return ", ".join(part for part in parts if part)
    return str(value)

# Supports the base Document class from langchain
# - https://github.com/langchain-ai/langchain/blob/master/libs/core/langchain_core/documents/base.py
class LangChainDocumentLoader:

    def __init__(self, documents: List[Document]):
        self.documents = documents

    async def load(self, metadata_source_index="title") -> List[Dict[str, str]]:
        # Mirror the sibling ``DocumentLoader.load()`` hardening:
        # ``self.documents`` is user-supplied (LangChainDocuments report source),
        # so a single malformed row — None, a dict from a JSON payload, or a
        # document with ``metadata=None`` — must not abort the entire load and
        # drop every other document already collected. Skip rows that aren't
        # Document-shaped, default ``None`` / missing metadata to ``{}``, and
        # drop rows without usable ``page_content`` so downstream string
        # operations don't see ``None``.
        docs: List[Dict[str, str]] = []
        for document in self.documents:
            if not hasattr(document, "page_content"):
                continue

            meta = getattr(document, "metadata", None)
            if not isinstance(meta, dict):
                meta = {}

            page_content = getattr(document, "page_content", None)
            if not page_content or (isinstance(page_content, str) and page_content.isspace()):
                continue

            # Standard LangChain loaders/retrievers populate
            # ``metadata["source"]`` without a ``title``; fall back to it
            # so source attribution is not silently dropped (which also
            # strips citations from the generated report). The selected
            # ``metadata_source_index`` still wins when present.
            url = _normalize_source(meta.get(metadata_source_index)) or _normalize_source(
                meta.get("source")
            )
            docs.append(
                {
                    "raw_content": str(page_content),
                    "url": url,
                }
            )
        return docs
