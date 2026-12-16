"""PDFEngine: parses a PDF page by page, using the right backend for each page.

    read info → classify each page → choose a backend per page
              → group consecutive pages into batches
              → split each batch into chunks (backend.max_workers) and parse them in parallel
              → pages that failed go up their ladder to the next backend, and again
              → put the results back in page order

A page fails when its backend raised, or gave no text for a page that is not blank.
A backend with a page_limit reads at most that many pages of one document; the rest
go to the next backend on their ladder, as if it had failed on them.
A chunk that runs past its time budget (backend.timeout x its pages) fails the same way.
"""

import logging
import time
from concurrent.futures import FIRST_COMPLETED, wait
from dataclasses import replace

from .page_classifier import PageClassifier
from .deadline import deadline
from .parallel import WorkerPools, max_workers, split_into_chunks, timeout
from .document_info import read_document_info
from .models import Batch, PageClassification, PagePlan, PageResult, PageType, ParsedPDF
from .registry import BackendRegistry

logger = logging.getLogger(__name__)


class PDFEngine:
    def __init__(self, classifier: PageClassifier, registry: BackendRegistry):
        self.classifier = classifier
        self.registry = registry
        self.pools = WorkerPools()  # shared by every document this engine parses

    def parse(self, pdf: bytes, source: str) -> ParsedPDF:
        """Parse raw PDF bytes. `source` (URL or path) is only used for provenance and logs."""
        info = read_document_info(pdf)
        plans = self._plan(pdf, info.page_count)
        results = sorted(self._parse_with_fallback(pdf, plans), key=lambda r: r.index)
        logger.info(f"Parsed {info.page_count} pages of {source}: {_summarise(results)}")
        return ParsedPDF(source=source, info=info, pages=tuple[PageResult, ...](results))

    def _plan(self, pdf: bytes, page_count: int) -> list[PagePlan]:
        classifications = self.classifier.classify(pdf, page_count)
        plans = [
            PagePlan(
                index=index,
                page_type=c.page_type,
                backend=self.registry.select(c.page_type).name,
                reason=c.reason,
            )
            for index, c in enumerate[PageClassification](classifications)
        ]
        for plan in plans:
            logger.debug(f"Page {plan.index + 1}: {plan.page_type.value} ({plan.reason}) -> {plan.backend}")
        logger.info(f"Classified {page_count} pages: {_count(plan.page_type.value for plan in plans)}")
        return plans

    def _parse_with_fallback(self, pdf: bytes, plans: list[PagePlan]) -> list[PageResult]:
        """Parse every page; a page that fails is tried again with the next backend on its ladder.

        Each round batches only the pages still failing, so pages that read well never pay
        for a costlier backend. A page that fails on every rung keeps its first result.
        """
        ladders = {plan.index: self.registry.ladder(plan.page_type) for plan in plans}
        rung = {plan.index: 0 for plan in plans}
        used: dict[str, int] = {}  # pages sent to each backend so far, for page_limit
        best: dict[int, PageResult] = {}
        todo = plans
        while todo:
            assigned, over_limit = [], []
            for plan in todo:
                backend = ladders[plan.index][rung[plan.index]]
                limit = getattr(backend, "page_limit", None)
                if limit is not None and used.get(backend.name, 0) >= limit:
                    over_limit.append(PageResult(index=plan.index, content="", backend=backend.name))
                    continue
                used[backend.name] = used.get(backend.name, 0) + 1
                assigned.append(replace(plan, backend=backend.name))
            if over_limit:
                logger.warning(f"{len(over_limit)} pages over {over_limit[0].backend}'s page limit, skipped")
            results = {r.index: r for r in self._run_all(group_into_batches(assigned), pdf) + over_limit}
            retry = []
            for plan in todo:
                result = results[plan.index]
                if plan.index not in best or result.content.strip():
                    best[plan.index] = result
                if _failed(result, plan) and rung[plan.index] + 1 < len(ladders[plan.index]):
                    rung[plan.index] += 1
                    nxt = ladders[plan.index][rung[plan.index]].name
                    logger.info(f"Page {plan.index + 1}: {result.backend} gave no text, trying {nxt}")
                    retry.append(plan)
            todo = retry
        return list(best.values())

    def _run_all(self, batches: list[Batch], pdf: bytes) -> list[PageResult]:
        """Run every batch of a round: each split into chunks, all chunks at once on their backends' pools.

        Each chunk has a time budget (backend.timeout x its pages) from when it starts. A chunk
        past its budget fails (its pages move up their ladder) and its call is left to finish
        in the background; a backend whose workers are all held that way gets no new chunks.
        """
        results: list[PageResult] = []
        running: dict = {}  # future -> _Chunk
        for batch in batches:
            backend = self.registry.get(batch.backend)
            for pages in split_into_chunks(batch.pages, max_workers(backend)):
                chunk = Batch(backend=batch.backend, pages=pages)
                if self.pools.is_blocked(backend):
                    results += _failed_chunk(chunk, "still busy with a call that timed out")
                    continue
                task = _Chunk(chunk, backend, pdf, self._run)
                running[self.pools.executor_for(backend).submit(task.run)] = task

        while running:
            done, _ = wait(running, timeout=0.05, return_when=FIRST_COMPLETED)
            for future in done:
                results += future.result()  # _run never raises
                del running[future]
            now = time.monotonic()
            for future, task in list(running.items()):
                if task.started is not None and task.budget is not None and now - task.started > task.budget:
                    results += _failed_chunk(task.chunk, f"timed out after {task.budget:g} s")
                    self.pools.mark_stuck(task.backend, future)
                    del running[future]
                elif task.started is None and self.pools.is_blocked(task.backend) and future.cancel():
                    results += _failed_chunk(task.chunk, "still busy with a call that timed out")
                    del running[future]
        return results

    def _run(self, batch: Batch, pdf: bytes) -> list[PageResult]:
        """One backend on one batch. If it raises, every page of the batch comes back empty (failed)."""
        try:
            return self.registry.get(batch.backend).parse(pdf, batch.pages)
        except Exception as e:
            logger.warning(f"PDF backend '{batch.backend}' failed on pages {[p + 1 for p in batch.pages]}: {e}")
            return [PageResult(index=index, content="", backend=batch.backend) for index in batch.pages]


class _Chunk:
    """One chunk of pages for one backend, with its time budget, counted from when it starts."""

    def __init__(self, chunk: Batch, backend, pdf: bytes, run):
        self.chunk, self.backend, self.pdf, self._run = chunk, backend, pdf, run
        per_page = timeout(backend)
        self.budget = per_page * len(chunk.pages) if per_page else None
        self.started: float | None = None

    def run(self) -> list[PageResult]:
        self.started = time.monotonic()
        with deadline(self.budget):  # the backend checks it between pages
            return self._run(self.chunk, self.pdf)


def _failed_chunk(chunk: Batch, why: str) -> list[PageResult]:
    logger.warning(f"PDF backend '{chunk.backend}' {why} on pages {[p + 1 for p in chunk.pages]}; trying the next backend")
    return [PageResult(index=index, content="", backend=chunk.backend) for index in chunk.pages]


def _failed(result: PageResult, plan: PagePlan) -> bool:
    return not result.content.strip() and plan.page_type is not PageType.BLANK


def group_into_batches(plans: list[PagePlan]) -> list[Batch]:
    """Group consecutive pages that use the same backend, so each backend is called once per run of pages.

    e.g. backends [text, text, docling, text] → [text 0-1], [docling 2], [text 3]
    """
    batches: list[Batch] = []
    for plan in plans:
        if batches and batches[-1].backend == plan.backend:
            last = batches[-1]
            batches[-1] = Batch(backend=last.backend, pages=last.pages + (plan.index,))
        else:
            batches.append(Batch(backend=plan.backend, pages=(plan.index,)))
    return batches


def _summarise(results: list[PageResult]) -> str:
    counts: dict[str, int] = {}
    for result in results:
        counts[result.backend] = counts.get(result.backend, 0) + 1
    return ", ".join(f"{count} via {name}" for name, count in counts.items()) or "no pages"


def _count(labels) -> str:
    counts: dict[str, int] = {}
    for label in labels:
        counts[label] = counts.get(label, 0) + 1
    return ", ".join(f"{count} {label}" for label, count in counts.items()) or "none"
