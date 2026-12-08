"""Running a backend's work in parallel: chunks of pages on that backend's own thread pool.

Every backend declares max_workers: how many chunks of a batch it can usefully work
on at once (default 1). The engine splits each batch into that many chunks of
consecutive pages and runs them on the backend's pool. One pool per backend, created
on first use and shared by every document in the process, so max_workers is also a
process-wide cap (15 scraper threads cannot start 15 x 4 OCR calls).

Threads, for now. PDFium allows one call at a time per process (PDFIUM_LOCK), so
threads give the PDFium-bound backends (text, table) no speed, and splitting them
costs lock hand-offs (a 512-page book took 25% longer), so they keep max_workers = 1.
Threads pay for backends that wait (vision: 20 pages with a 1 s model call took
21 s on one worker, 5 s on four). executor_for() is the one place to change to put a backend on a
process pool later, with no change to any backend.
"""

import logging
import threading
from concurrent.futures import Executor, ThreadPoolExecutor
from typing import Sequence

from .backends import PageBackend

logger = logging.getLogger(__name__)


def max_workers(backend: PageBackend) -> int:
    return max(1, int(getattr(backend, "max_workers", 1)))


def split_into_chunks(pages: Sequence[int], chunks: int) -> list[tuple[int, ...]]:
    """Split pages into at most `chunks` runs of consecutive pages, as even as possible, in order.

    e.g. 10 pages into 4 chunks → sizes 3, 3, 2, 2
    """
    pages = tuple(pages)
    chunks = max(1, min(chunks, len(pages)))
    size, extra = divmod(len(pages), chunks)
    out, start = [], 0
    for i in range(chunks):
        end = start + size + (1 if i < extra else 0)
        out.append(pages[start:end])
        start = end
    return out


def timeout(backend: PageBackend) -> float | None:
    """Seconds a page before the engine gives up on it; None (no attribute) means no limit."""
    value = getattr(backend, "timeout", None)
    return float(value) if value else None


class WorkerPools:
    """One thread pool per backend, sized by its max_workers; created on first use.

    Also tracks calls that ran past their time budget. Python cannot stop a thread, so
    such a call keeps its worker until it returns; once every worker of a backend is
    held that way, the backend is blocked: the engine sends it no new work (its pages
    move up their ladder at once) until a stuck call finishes.
    """

    def __init__(self):
        self._pools: dict[str, Executor] = {}
        self._stuck: dict[str, int] = {}
        self._lock = threading.Lock()

    def mark_stuck(self, backend: PageBackend, future) -> None:
        """A call of `backend` is past its budget; count it until it finishes."""
        with self._lock:
            self._stuck[backend.name] = self._stuck.get(backend.name, 0) + 1

        def finished(_):
            with self._lock:
                self._stuck[backend.name] -= 1
            logger.warning(f"PDF backend '{backend.name}': a call that timed out has finished; its worker is free again")

        future.add_done_callback(finished)

    def is_blocked(self, backend: PageBackend) -> bool:
        with self._lock:
            return self._stuck.get(backend.name, 0) >= max_workers(backend)

    def executor_for(self, backend: PageBackend) -> Executor:
        with self._lock:
            if backend.name not in self._pools:
                self._pools[backend.name] = ThreadPoolExecutor(
                    max_workers=max_workers(backend), thread_name_prefix=f"pdf-{backend.name}"
                )
            return self._pools[backend.name]
