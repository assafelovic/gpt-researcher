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
* Settings and credentials are part of the key, never of the entry. The key
  covers every setting the retriever read when it was constructed, so a new
  region, endpoint or API key misses instead of replaying another setup's
  results.
* Files are readable by the owner only, and the directory has a size limit.
* A cache failure is never a research failure: unreadable, corrupt or
  mismatched entries count as misses, and failed writes are logged and
  counted.
"""

from __future__ import annotations

import asyncio
import enum
import hashlib
import json
import logging
import math
import os
import tempfile
import threading
import time
from collections.abc import Callable, Iterable, Mapping
from contextlib import AbstractContextManager, nullcontext
from pathlib import Path
from types import ModuleType
from typing import Any
from urllib.parse import urlsplit

from ..document.pdf_tables import pdf_tables_enabled
from .url_security import _private_urls_allowed

logger = logging.getLogger(__name__)

# Bump when the on-disk entry layout changes; older entries become misses.
CACHE_FORMAT_VERSION = 2

SEARCH_NAMESPACE = "search"
SCRAPE_NAMESPACE = "scrape"
NAMESPACES = (SEARCH_NAMESPACE, SCRAPE_NAMESPACE)

MODE_READ_WRITE = "read_write"
MODE_READ_ONLY = "read_only"
MODE_REFRESH = "refresh"
MODES = (MODE_READ_WRITE, MODE_READ_ONLY, MODE_REFRESH)

DEFAULT_TTL_SECONDS = 86_400
DEFAULT_MAX_MB = 500

# Larger entries are neither written nor read, so one huge or damaged file
# cannot exhaust memory :-)
MAX_ENTRY_BYTES = 10 * 1024 * 1024

# Entries dated further ahead than this are damaged, not clock skew :-)
_CLOCK_SKEW_SECONDS = 300

# The fields of a scraped row that downstream code reads. Anything else a
# backend adds is transient and is not persisted. The URL is left out because
# it can carry a signature or token; the reader already knows it :-)
_SCRAPE_FIELDS = ("raw_content", "image_urls", "title")

_FINGERPRINT_DEPTH = 4


def _canonical_json(value: Any) -> str:
    return json.dumps(value, sort_keys=True, ensure_ascii=False, separators=(",", ":"))


def _describe(value: Any, depth: int = _FINGERPRINT_DEPTH) -> Any:
    """Reduce ``value`` to JSON data that is equal for equal settings.

    Objects are described by type and attributes, never by ``repr``, which can
    hold a memory address and would make every key unique :-)
    """
    if isinstance(value, enum.Enum):
        return [type(value).__qualname__, value.name]
    if value is None or isinstance(value, (bool, int, float, str)):
        return value
    if isinstance(value, bytes):
        return hashlib.sha256(value).hexdigest()
    kind = f"{type(value).__module__}.{type(value).__qualname__}"
    if depth <= 0:
        return kind
    if isinstance(value, Mapping):
        return {str(k): _describe(v, depth - 1) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [_describe(v, depth - 1) for v in value]
    if isinstance(value, (set, frozenset)):
        return sorted(_canonical_json(_describe(v, depth - 1)) for v in value)
    if callable(value):
        return [kind, getattr(value, "__qualname__", "")]
    if isinstance(value, (ModuleType, logging.Logger)) or not hasattr(value, "__dict__"):
        return kind
    return [kind, _describe(vars(value), depth - 1)]


def retriever_settings(retriever: Any) -> str:
    """Return a digest of the settings ``retriever`` was constructed with.

    Retrievers read their environment variables and headers in ``__init__``
    and keep them on ``self``, so the instance state covers regions, time
    ranges, endpoints, extra arguments and credentials without a list of
    variable names. Only the digest is used, and only inside the key :-)
    """
    state = {
        name: value
        for name, value in getattr(retriever, "__dict__", {}).items()
        if name not in ("query", "query_domains")
    }
    return hashlib.sha256(_canonical_json(_describe(state)).encode("utf-8", "surrogatepass")).hexdigest()


# On Windows a reader holding a file open can prevent os.replace, and opening
# a file during replacement can fail too. Workers use separate cache instances,
# so share a bounded set of locks for the short read and rename operations.
_ENTRY_LOCKS = tuple(threading.Lock() for _ in range(64)) if os.name == "nt" else ()


def _entry_io(path: Path) -> AbstractContextManager[object]:
    if not _ENTRY_LOCKS:
        return nullcontext()
    return _ENTRY_LOCKS[hash(path) % len(_ENTRY_LOCKS)]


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
        max_mb: Approximate size limit of the directory. The oldest entries
            are removed when it is exceeded. ``0`` means no limit.
    """

    def __init__(
        self,
        directory: str | os.PathLike[str],
        ttl_seconds: float = DEFAULT_TTL_SECONDS,
        mode: str = MODE_READ_WRITE,
        clock: Callable[[], float] = time.time,
        max_mb: float = DEFAULT_MAX_MB,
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
        if max_mb is None or max_mb < 0:
            raise ValueError(
                f"RESEARCH_CACHE_MAX_MB must be a non-negative number of megabytes "
                f"(0 is unlimited), got {max_mb!r}"
            )
        self.directory = Path(os.path.expanduser(os.fspath(directory)))
        self.max_bytes = int(max_mb * 1024 * 1024)
        # Infinite, so the first write also checks what earlier runs left :-)
        self._unchecked_bytes = math.inf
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
            ValueError: ``RESEARCH_CACHE_MODE``, ``RESEARCH_CACHE_TTL`` or
                ``RESEARCH_CACHE_MAX_MB`` is invalid.
        """
        directory = getattr(cfg, "research_cache_dir", None)
        if not isinstance(directory, (str, os.PathLike)) or not os.fspath(directory).strip():
            return None
        ttl = getattr(cfg, "research_cache_ttl", DEFAULT_TTL_SECONDS)
        if ttl is None:
            ttl = DEFAULT_TTL_SECONDS
        max_mb = getattr(cfg, "research_cache_max_mb", DEFAULT_MAX_MB)
        if max_mb is None:
            max_mb = DEFAULT_MAX_MB
        mode = getattr(cfg, "research_cache_mode", None) or MODE_READ_WRITE
        return cls(
            os.fspath(directory).strip(),
            ttl_seconds=ttl,
            mode=str(mode).strip().lower(),
            max_mb=max_mb,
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
        return hashlib.sha256(material.encode("utf-8", "surrogatepass")).hexdigest()

    def _path(self, namespace: str, key: str) -> Path:
        return self.directory / namespace / key[:2] / f"{key}.json"

    def _is_expired(self, created_at: Any) -> bool:
        if not self.ttl_seconds:
            return False
        if not isinstance(created_at, (int, float)):
            return True
        # Written so that NaN and far-future dates count as expired :-)
        return not -_CLOCK_SKEW_SECONDS <= self._clock() - created_at <= self.ttl_seconds

    @staticmethod
    def _load(path: Path) -> Any:
        with _entry_io(path), open(path, "rb") as fh:
            payload = fh.read(MAX_ENTRY_BYTES + 1)
        if len(payload) > MAX_ENTRY_BYTES:
            raise ValueError("entry is too large")
        return json.loads(payload)

    def get(self, namespace: str, parts: dict[str, Any]) -> Any | None:
        """Return the cached value for ``parts``, or ``None`` on a miss."""
        if namespace not in NAMESPACES:
            raise ValueError(f"Unknown research cache namespace {namespace!r}")
        if self.mode == MODE_REFRESH:
            self._count(f"{namespace}_misses")
            return None

        key = self.make_key(namespace, parts)
        try:
            entry = self._load(self._path(namespace, key))
        except FileNotFoundError:
            entry = None
        except (OSError, ValueError, RecursionError) as exc:
            logger.debug("Ignoring unreadable research cache entry %s: %s", key, exc)
            entry = None

        if (
            not isinstance(entry, dict)
            or entry.get("version") != CACHE_FORMAT_VERSION
            or entry.get("key") != key
            or not self._is_valid(namespace, entry.get("value"))
            or self._is_expired(entry.get("created_at"))
        ):
            self._count(f"{namespace}_misses")
            return None

        self._count(f"{namespace}_hits")
        return entry["value"]

    @staticmethod
    def _is_valid(namespace: str, value: Any) -> bool:
        """Whether a stored value has the shape downstream code indexes into."""
        if namespace == SEARCH_NAMESPACE:
            return isinstance(value, list) and all(isinstance(r, dict) for r in value)
        return (
            isinstance(value, dict)
            and isinstance(value.get("raw_content"), str)
            and bool(value["raw_content"])
            and isinstance(value.get("image_urls"), list)
            and all(
                isinstance(img, dict)
                and isinstance(img.get("url"), str)
                and isinstance(img.get("score"), (int, float))
                for img in value["image_urls"]
            )
        )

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
            payload = json.dumps(entry, ensure_ascii=False).encode("utf-8")
        except (TypeError, ValueError, RecursionError) as exc:
            # A retriever returned something JSON can't hold; skip, don't fail.
            logger.debug("Not caching non-JSON research cache value %s: %s", key, exc)
            self._count("write_errors")
            return False

        if len(payload) > MAX_ENTRY_BYTES:
            logger.debug("Not caching oversized research cache value %s", key)
            return False

        path = self._path(namespace, key)
        tmp_name = None
        try:
            # One level at a time: with parents=True only the last directory
            # would get the private mode. Temp files are created 0600 :-)
            self.directory.mkdir(mode=0o700, parents=True, exist_ok=True)
            path.parent.parent.mkdir(mode=0o700, exist_ok=True)
            path.parent.mkdir(mode=0o700, exist_ok=True)
            with tempfile.NamedTemporaryFile(
                dir=path.parent,
                prefix=f".{key[:8]}-",
                suffix=".tmp",
                delete=False,
            ) as fh:
                tmp_name = fh.name
                fh.write(payload)
            with _entry_io(path):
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
        self._limit_size(len(payload))
        return True

    # ------------------------------------------------------------ maintenance

    def _limit_size(self, written: int) -> None:
        """Remove the oldest files once the directory exceeds its limit.

        Listing the directory on every write would be slow, so it happens on
        the first write and then after every 5% of the limit written :-)
        """
        if not self.max_bytes:
            return
        with self._lock:
            self._unchecked_bytes += written
            if self._unchecked_bytes < self.max_bytes * 0.05:
                return
            self._unchecked_bytes = 0

        files = []
        for namespace in NAMESPACES:
            # Includes temp files that a killed process left behind :-)
            for path in (self.directory / namespace).glob("*/*"):
                try:
                    info = path.stat()
                except OSError:
                    continue
                files.append((info.st_mtime, info.st_size, path))
        total = sum(size for _, size, _ in files)
        if total <= self.max_bytes:
            return
        for _, size, path in sorted(files, key=lambda item: item[0]):
            if total <= self.max_bytes * 0.9:
                break
            try:
                path.unlink()
            except OSError:
                continue
            total -= size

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
                entry = self._load(path)
                stale = (
                    not isinstance(entry, dict)
                    or entry.get("version") != CACHE_FORMAT_VERSION
                    or self._is_expired(entry.get("created_at"))
                )
            except (OSError, ValueError, RecursionError):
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
        settings: str,
    ) -> dict[str, Any]:
        domains = sorted({d for d in (query_domains or []) if isinstance(d, str) and d})
        return {
            "retriever": retriever_name,
            "query": query,
            "query_domains": domains,
            "max_results": max_results,
            "settings": settings,
        }

    def get_search_results(
        self,
        retriever_name: str,
        query: str,
        query_domains: Iterable[str] | None = None,
        max_results: int | None = None,
        settings: str = "",
    ) -> list[dict[str, Any]] | None:
        """Return cached results for one retriever search, or ``None``.

        ``settings`` is the digest from :func:`retriever_settings`.
        """
        return self.get(
            SEARCH_NAMESPACE,
            self._search_parts(retriever_name, query, query_domains, max_results, settings),
        )

    def set_search_results(
        self,
        retriever_name: str,
        query: str,
        query_domains: Iterable[str] | None,
        max_results: int | None,
        results: Any,
        settings: str = "",
    ) -> bool:
        """Store a non-empty list of result dicts. Anything else is skipped."""
        if not isinstance(results, list) or not results:
            return False
        if not all(isinstance(r, dict) for r in results):
            return False
        return self.set(
            SEARCH_NAMESPACE,
            self._search_parts(retriever_name, query, query_domains, max_results, settings),
            results,
        )

    # ------------------------------------------------------------ scrape API

    @staticmethod
    def _scrape_parts(scraper: str, url: str) -> dict[str, Any] | None:
        """Return the key for one page, or ``None`` when it must not be cached."""
        try:
            address = urlsplit(url)
            if address.username or address.password:
                return None
        except ValueError:
            return None
        # A cache hit skips the scraper's URL check, so a page fetched while
        # private addresses were allowed is not served once they are not :-)
        return {
            "scraper": scraper,
            "url": url,
            "private_urls": _private_urls_allowed(),
            "pdf_tables": pdf_tables_enabled(),
        }

    def get_scraped_page(self, scraper: str, url: str) -> dict[str, Any] | None:
        """Return the cached scrape row for ``url`` with ``scraper``, or ``None``."""
        parts = self._scrape_parts(scraper, url)
        value = self.get(SCRAPE_NAMESPACE, parts) if parts else None
        return {"url": url, **value} if value else None

    def set_scraped_page(self, scraper: str, row: Any) -> bool:
        """Store a successful scrape row. Failed or empty rows are skipped."""
        if not isinstance(row, dict):
            return False
        url = row.get("url")
        if not isinstance(url, str) or not url:
            return False
        parts = self._scrape_parts(scraper, url)
        value = {field: row.get(field) for field in _SCRAPE_FIELDS}
        if not isinstance(value["image_urls"], list):
            value["image_urls"] = []
        if not isinstance(value["title"], str):
            value["title"] = ""
        if parts is None or not self._is_valid(SCRAPE_NAMESPACE, value):
            return False
        return self.set(SCRAPE_NAMESPACE, parts, value)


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
    selection and on remote server state, not only on the query. A retriever
    can opt out with ``cacheable = False``.
    """
    search_kwargs: dict[str, Any] = {}
    if max_results is not None:
        search_kwargs["max_results"] = max_results

    retriever_name = getattr(retriever_class, "__name__", type(retriever_instance).__name__)
    use_cache = (
        cache is not None
        and "mcpretriever" not in retriever_name.lower()
        and getattr(retriever_instance, "cacheable", True)
    )

    if use_cache:
        provider = f"{getattr(retriever_class, '__module__', '')}.{retriever_name}"
        # A cache miss uses the domains twice. Snapshot one-shot iterables
        # so the write cannot fall back to the unrestricted search key.
        domains = tuple(query_domains) if query_domains is not None else None
        key = (provider, query, domains, max_results)
        settings = retriever_settings(retriever_instance)
        cached = await asyncio.to_thread(cache.get_search_results, *key, settings)
        if cached is not None:
            logger.info("Research cache hit for %s search: %s", retriever_name, query)
            return cached

    results = await asyncio.to_thread(retriever_instance.search, **search_kwargs)

    if use_cache:
        await asyncio.to_thread(cache.set_search_results, *key, results, settings)
    return results
