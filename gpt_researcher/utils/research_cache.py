"""Opt-in, on-disk cache for retriever search results and scraped pages.

Re-running research on a topic normally repeats every search API call and
re-scrapes every page fetched a few minutes earlier. With
``RESEARCH_CACHE_DIR`` set, those results are kept on disk and reused
across runs, processes and restarts until they are ``RESEARCH_CACHE_TTL``
seconds old.

Design constraints:

* Disabled by default. Without ``RESEARCH_CACHE_DIR`` nothing is read or
  written and research behaves exactly as before.
* Only good results are stored. Empty search results and failed scrapes are
  never cached, so a transient outage or a block page is not pinned for the
  TTL.
* Entries are plain JSON, never pickle, so a shared or copied cache
  directory cannot execute code. File names are SHA-256 digests, so queries
  and URLs do not leak into directory listings.
* Writes are atomic (temp file + ``os.replace``), so several runs or worker
  processes can share one directory.
* A cache failure is never a research failure: unreadable, corrupt or
  mismatched entries count as misses, and failed writes are logged and
  counted.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import os
import tempfile
import threading
import time
from collections.abc import Callable, Iterable
from pathlib import Path
from typing import Any

logger = logging.getLogger(__name__)

# Bump when the on-disk entry layout changes; older entries become misses.
CACHE_FORMAT_VERSION = 1

SEARCH_NAMESPACE = "search"
SCRAPE_NAMESPACE = "scrape"
NAMESPACES = (SEARCH_NAMESPACE, SCRAPE_NAMESPACE)

MODE_READ_WRITE = "read_write"
MODE_READ_ONLY = "read_only"
MODE_REFRESH = "refresh"
MODES = (MODE_READ_WRITE, MODE_READ_ONLY, MODE_REFRESH)

DEFAULT_TTL_SECONDS = 86_400

# The fields of a scraped row that downstream code reads. Anything else a
# backend adds is transient and is not persisted.
_SCRAPE_FIELDS = ("url", "raw_content", "image_urls", "title")


def _canonical_json(value: Any) -> str:
    return json.dumps(value, sort_keys=True, ensure_ascii=False, separators=(",", ":"))


class ResearchCache:
    """A small, process-safe JSON cache rooted at one directory.

    Args:
        directory: Root directory. Created on first write.
        ttl_seconds: Age after which an entry is treated as a miss.
            ``0`` keeps entries forever.
        mode: ``read_write`` (default) reads fresh entries and stores new
            ones; ``read_only`` replays without writing; ``refresh`` ignores
            existing entries and overwrites them.
        clock: Returns the current time in seconds. Injectable for tests.
    """

    def __init__(
        self,
        directory: str | os.PathLike[str],
        ttl_seconds: float = DEFAULT_TTL_SECONDS,
        mode: str = MODE_READ_WRITE,
        clock: Callable[[], float] = time.time,
    ) -> None:
        if mode not in MODES:
            raise ValueError(
                f"RESEARCH_CACHE_MODE must be one of {', '.join(MODES)}, got {mode!r}"
            )
        if ttl_seconds is None or ttl_seconds < 0:
            raise ValueError(
                f"RESEARCH_CACHE_TTL must be a non-negative number of seconds "
                f"(0 never expires), got {ttl_seconds!r}"
            )
        self.directory = Path(os.path.expanduser(os.fspath(directory)))
        self.ttl_seconds = float(ttl_seconds)
        self.mode = mode
        self._clock = clock
        self._lock = threading.Lock()
        self._stats: dict[str, int] = {
            f"{ns}_{kind}": 0 for ns in NAMESPACES for kind in ("hits", "misses")
        }
        self._stats["writes"] = 0
        self._stats["write_errors"] = 0

    # ------------------------------------------------------------------ setup

    @classmethod
    def from_config(cls, cfg: Any) -> ResearchCache | None:
        """Build a cache from a :class:`~gpt_researcher.config.Config`.

        Returns ``None`` when ``RESEARCH_CACHE_DIR`` is unset or empty, which
        is the default.

        Raises:
            ValueError: ``RESEARCH_CACHE_MODE`` or ``RESEARCH_CACHE_TTL`` is
                invalid.
        """
        directory = getattr(cfg, "research_cache_dir", None)
        if not isinstance(directory, (str, os.PathLike)) or not os.fspath(directory).strip():
            return None
        ttl = getattr(cfg, "research_cache_ttl", DEFAULT_TTL_SECONDS)
        if ttl is None:
            ttl = DEFAULT_TTL_SECONDS
        mode = getattr(cfg, "research_cache_mode", None) or MODE_READ_WRITE
        return cls(
            os.fspath(directory).strip(),
            ttl_seconds=ttl,
            mode=str(mode).strip().lower(),
        )

    # ------------------------------------------------------------------ stats

    @property
    def stats(self) -> dict[str, int]:
        """A snapshot of hit, miss and write counters for this instance."""
        with self._lock:
            return dict(self._stats)

    def _count(self, name: str) -> None:
        with self._lock:
            self._stats[name] += 1

    # -------------------------------------------------------------- low level

    @staticmethod
    def make_key(namespace: str, parts: dict[str, Any]) -> str:
        """Return the stable SHA-256 key for ``parts`` within ``namespace``."""
        material = _canonical_json({"ns": namespace, "v": CACHE_FORMAT_VERSION, "k": parts})
        return hashlib.sha256(material.encode("utf-8")).hexdigest()

    def _path(self, namespace: str, key: str) -> Path:
        return self.directory / namespace / key[:2] / f"{key}.json"

    def _is_expired(self, created_at: Any) -> bool:
        if not self.ttl_seconds:
            return False
        if not isinstance(created_at, (int, float)):
            return True
        return self._clock() - created_at > self.ttl_seconds

    def get(self, namespace: str, parts: dict[str, Any]) -> Any | None:
        """Return the cached value for ``parts``, or ``None`` on a miss."""
        if namespace not in NAMESPACES:
            raise ValueError(f"Unknown research cache namespace {namespace!r}")
        if self.mode == MODE_REFRESH:
            self._count(f"{namespace}_misses")
            return None

        key = self.make_key(namespace, parts)
        try:
            with open(self._path(namespace, key), encoding="utf-8") as fh:
                entry = json.load(fh)
        except FileNotFoundError:
            entry = None
        except (OSError, ValueError) as exc:
            logger.debug("Ignoring unreadable research cache entry %s: %s", key, exc)
            entry = None

        if (
            not isinstance(entry, dict)
            or entry.get("version") != CACHE_FORMAT_VERSION
            or entry.get("key") != key
            or "value" not in entry
            or self._is_expired(entry.get("created_at"))
        ):
            self._count(f"{namespace}_misses")
            return None

        self._count(f"{namespace}_hits")
        return entry["value"]

    def set(self, namespace: str, parts: dict[str, Any], value: Any) -> bool:
        """Store ``value`` for ``parts``. Returns whether it was written."""
        if namespace not in NAMESPACES:
            raise ValueError(f"Unknown research cache namespace {namespace!r}")
        if self.mode == MODE_READ_ONLY:
            return False

        key = self.make_key(namespace, parts)
        entry = {
            "version": CACHE_FORMAT_VERSION,
            "key": key,
            "created_at": self._clock(),
            "value": value,
        }
        try:
            payload = json.dumps(entry, ensure_ascii=False)
        except (TypeError, ValueError) as exc:
            # A retriever returned something JSON can't hold; skip, don't fail.
            logger.debug("Not caching non-JSON research cache value %s: %s", key, exc)
            self._count("write_errors")
            return False

        path = self._path(namespace, key)
        tmp_name = None
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            with tempfile.NamedTemporaryFile(
                "w",
                encoding="utf-8",
                dir=path.parent,
                prefix=f".{key[:8]}-",
                suffix=".tmp",
                delete=False,
            ) as fh:
                tmp_name = fh.name
                fh.write(payload)
            os.replace(tmp_name, path)
            tmp_name = None
        except OSError as exc:
            logger.warning("Could not write research cache entry to %s: %s", path, exc)
            self._count("write_errors")
            return False
        finally:
            if tmp_name is not None:
                try:
                    os.unlink(tmp_name)
                except OSError:
                    pass

        self._count("writes")
        return True

    # ------------------------------------------------------------ maintenance

    def _entry_files(self) -> Iterable[Path]:
        for namespace in NAMESPACES:
            root = self.directory / namespace
            if root.is_dir():
                yield from root.glob("*/*.json")

    def prune_expired(self) -> int:
        """Delete expired and unreadable entries. Returns how many were removed."""
        removed = 0
        for path in self._entry_files():
            try:
                with open(path, encoding="utf-8") as fh:
                    entry = json.load(fh)
                stale = (
                    not isinstance(entry, dict)
                    or entry.get("version") != CACHE_FORMAT_VERSION
                    or self._is_expired(entry.get("created_at"))
                )
            except (OSError, ValueError):
                stale = True
            if stale:
                try:
                    path.unlink()
                    removed += 1
                except OSError:
                    pass
        return removed

    def clear(self) -> int:
        """Delete every entry. Returns how many were removed."""
        removed = 0
        for path in list(self._entry_files()):
            try:
                path.unlink()
                removed += 1
            except OSError:
                pass
        return removed

    # ------------------------------------------------------------ search API

    @staticmethod
    def _search_parts(
        retriever_name: str,
        query: str,
        query_domains: Iterable[str] | None,
        max_results: int | None,
    ) -> dict[str, Any]:
        domains = sorted({d for d in (query_domains or []) if isinstance(d, str) and d})
        return {
            "retriever": retriever_name,
            "query": query,
            "query_domains": domains,
            "max_results": max_results,
        }

    def get_search_results(
        self,
        retriever_name: str,
        query: str,
        query_domains: Iterable[str] | None = None,
        max_results: int | None = None,
    ) -> list[dict[str, Any]] | None:
        """Return cached results for one retriever search, or ``None``."""
        value = self.get(
            SEARCH_NAMESPACE,
            self._search_parts(retriever_name, query, query_domains, max_results),
        )
        if not isinstance(value, list):
            return None
        return value

    def set_search_results(
        self,
        retriever_name: str,
        query: str,
        query_domains: Iterable[str] | None,
        max_results: int | None,
        results: Any,
    ) -> bool:
        """Store a non-empty list of result dicts. Anything else is skipped."""
        if not isinstance(results, list) or not results:
            return False
        if not all(isinstance(r, dict) for r in results):
            return False
        return self.set(
            SEARCH_NAMESPACE,
            self._search_parts(retriever_name, query, query_domains, max_results),
            results,
        )

    # ------------------------------------------------------------ scrape API

    def get_scraped_page(self, scraper: str, url: str) -> dict[str, Any] | None:
        """Return the cached scrape row for ``url`` with ``scraper``, or ``None``."""
        value = self.get(SCRAPE_NAMESPACE, {"scraper": scraper, "url": url})
        if not isinstance(value, dict) or not value.get("raw_content"):
            return None
        return value

    def set_scraped_page(self, scraper: str, row: Any) -> bool:
        """Store a successful scrape row. Failed or empty rows are skipped."""
        if not isinstance(row, dict):
            return False
        url = row.get("url")
        raw_content = row.get("raw_content")
        if not isinstance(url, str) or not url or not isinstance(raw_content, str) or not raw_content:
            return False
        value = {field: row.get(field) for field in _SCRAPE_FIELDS}
        if not isinstance(value["image_urls"], list):
            value["image_urls"] = []
        if not isinstance(value["title"], str):
            value["title"] = ""
        return self.set(SCRAPE_NAMESPACE, {"scraper": scraper, "url": url}, value)


async def cached_retriever_search(
    retriever_instance: Any,
    retriever_class: Any,
    query: str,
    query_domains: Iterable[str] | None,
    max_results: int | None,
    cache: ResearchCache | None,
) -> Any:
    """Run ``retriever_instance.search`` off the event loop, through ``cache``.

    MCP retrievers are never cached: their output depends on LLM tool
    selection and on remote server state, not only on the query.
    """
    search_kwargs: dict[str, Any] = {}
    if max_results is not None:
        search_kwargs["max_results"] = max_results

    retriever_name = getattr(retriever_class, "__name__", type(retriever_instance).__name__)
    use_cache = cache is not None and "mcpretriever" not in retriever_name.lower()

    if use_cache:
        cached = cache.get_search_results(retriever_name, query, query_domains, max_results)
        if cached is not None:
            logger.info("Research cache hit for %s search: %s", retriever_name, query)
            return cached

    results = await asyncio.to_thread(retriever_instance.search, **search_kwargs)

    if use_cache:
        cache.set_search_results(retriever_name, query, query_domains, max_results, results)
    return results
