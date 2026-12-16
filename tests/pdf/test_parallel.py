"""The engine's parallelism: batches split into chunks, run on each backend's own pool."""

import threading
import time

import pytest

from gpt_researcher.document.pdf import BackendRegistry, PageClassification, PageResult, PageType, PDFEngine
from gpt_researcher.document.pdf.parallel import max_workers, split_into_chunks

from .synthetic_pdf import PROSE, Page, build_document

PDF = build_document([Page(lines=[("Helvetica", PROSE, 10)])] * 12)


class Slow:
    """A backend whose calls take `delay` seconds each, recording how many run at once."""

    def __init__(self, name, cost, handles, workers, delay=0.15, fail_on=()):
        self.name, self.cost, self.handles = name, cost, frozenset(handles)
        self.max_workers, self.page_limit = workers, None
        self.delay, self.fail_on = delay, set(fail_on)
        self.calls, self.running, self.peak, self.threads = [], 0, 0, set()
        self._lock = threading.Lock()

    def is_available(self):
        return True

    def parse(self, pdf, pages):
        with self._lock:
            self.calls.append(tuple(pages))
            self.running += 1
            self.peak = max(self.peak, self.running)
            self.threads.add(threading.current_thread().name)
        try:
            time.sleep(self.delay)
            if self.fail_on & set(pages):
                raise RuntimeError("chunk failed")
            return [PageResult(index=i, content=f"{self.name} page {i}", backend=self.name) for i in pages]
        finally:
            with self._lock:
                self.running -= 1


class FixedClassifier:
    def __init__(self, types):
        self.types = types

    def classify(self, pdf, page_count):
        return [PageClassification(page_type=t, features=None, reason="test") for t in self.types[:page_count]]


def engine(types, *backends):
    return PDFEngine(FixedClassifier(types), BackendRegistry(backends))


def test_split_into_chunks_keeps_pages_in_order_and_even():
    assert split_into_chunks(range(10), 4) == [(0, 1, 2), (3, 4, 5), (6, 7), (8, 9)]
    assert split_into_chunks([5, 6], 4) == [(5,), (6,)]  # never more chunks than pages
    assert split_into_chunks([3], 1) == [(3,)]


def test_max_workers_defaults_to_one():
    class Plain:
        pass

    assert max_workers(Plain()) == 1


def test_a_batch_runs_as_chunks_at_the_same_time():
    text = Slow("text", 0, {PageType.TEXT}, workers=4)
    start = time.perf_counter()
    pages = engine([PageType.TEXT] * 12, text).parse(PDF, "doc").pages
    elapsed = time.perf_counter() - start
    assert len(text.calls) == 4 and text.peak == 4
    assert elapsed < 2 * text.delay  # 4 chunks at once, not one after another
    assert [p.index for p in pages] == list(range(12))
    assert all(p.content == f"text page {p.index}" for p in pages)


def test_max_workers_caps_calls_across_documents():
    text = Slow("text", 0, {PageType.TEXT}, workers=2)
    e = engine([PageType.TEXT] * 12, text)
    threads = [threading.Thread(target=e.parse, args=(PDF, f"doc {i}")) for i in range(3)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert text.peak == 2  # three documents at once, still two calls at most


def test_different_backends_run_at_the_same_time():
    text = Slow("text", 0, {PageType.TEXT}, workers=1)
    table = Slow("table", 1, {PageType.TABLE}, workers=1)
    start = time.perf_counter()
    engine([PageType.TEXT] * 6 + [PageType.TABLE] * 6, text, table).parse(PDF, "doc")
    assert time.perf_counter() - start < 2 * text.delay  # both batches at once


def test_a_failing_chunk_sends_only_its_own_pages_up_the_ladder():
    table = Slow("table", 1, {PageType.TABLE}, workers=3, fail_on={5})  # chunks 0-3, 4-7, 8-11
    text = Slow("text", 0, {PageType.TEXT}, workers=1, delay=0)
    pages = engine([PageType.TABLE] * 12, table, text).parse(PDF, "doc").pages
    assert [p.index for p in pages if p.backend == "text"] == [4, 5, 6, 7]
    assert all(p.backend == "table" for p in pages if p.index not in (4, 5, 6, 7))


def test_every_chunk_runs_on_its_backends_pool_so_it_can_time_out():
    text = Slow("text", 0, {PageType.TEXT}, workers=1, delay=0)
    engine([PageType.TEXT] * 3, text).parse(PDF, "doc")
    assert text.threads == {"pdf-text_0"}


# --- Time budgets ----------------------------------------------------------------------


def test_a_chunk_past_its_budget_moves_up_the_ladder_without_waiting_for_it():
    table = Slow("table", 1, {PageType.TABLE}, workers=1, delay=1.0)
    table.timeout = 0.05  # a page: 4 pages → 0.2 s budget
    text = Slow("text", 0, {PageType.TEXT}, workers=1, delay=0)
    start = time.perf_counter()
    pages = engine([PageType.TABLE] * 4, table, text).parse(PDF, "doc").pages
    assert time.perf_counter() - start < 0.6  # did not wait the full second
    assert [p.backend for p in pages] == ["text"] * 4


def test_a_backend_stuck_past_its_budget_gets_no_new_work_until_it_finishes():
    table = Slow("table", 1, {PageType.TABLE}, workers=1, delay=0.6)
    table.timeout = 0.05
    text = Slow("text", 0, {PageType.TEXT}, workers=1, delay=0)
    e = engine([PageType.TABLE] * 2, table, text)
    e.parse(PDF, "doc 1")  # times out; its call keeps the only table worker
    start = time.perf_counter()
    pages = e.parse(PDF, "doc 2").pages
    assert time.perf_counter() - start < 0.2  # sent straight to text, not queued behind the stuck call
    assert [p.backend for p in pages] == ["text", "text"] and len(table.calls) == 1
    time.sleep(0.7)  # the stuck call finishes and frees its worker
    table.delay = 0
    assert [p.backend for p in e.parse(PDF, "doc 3").pages] == ["table", "table"]


def test_the_budget_counts_from_when_a_chunk_starts_not_while_it_queues():
    table = Slow("table", 1, {PageType.TABLE}, workers=1, delay=0.15)
    table.timeout = 0.1  # 2 pages → 0.2 s, more than one call but less than two
    text = Slow("text", 0, {PageType.TEXT}, workers=1, delay=0)
    e = engine([PageType.TABLE] * 2, table, text)
    results = []
    threads = [threading.Thread(target=lambda: results.append(e.parse(PDF, "doc"))) for _ in range(2)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert all(p.backend == "table" for r in results for p in r.pages)  # the second waited, then ran in time


def test_a_backend_stops_between_pages_once_out_of_time():
    from gpt_researcher.document.pdf import TextBackend
    from gpt_researcher.document.pdf.deadline import deadline

    pdf = build_document([Page(lines=[("Helvetica", PROSE, 10)])] * 3)
    with deadline(-1):  # already over budget
        results = TextBackend().parse(pdf, [0, 1, 2])
    assert [r.content for r in results] == ["", "", ""]
    assert all(r.content for r in TextBackend().parse(pdf, [0, 1, 2]))  # no budget outside the engine


@pytest.mark.parametrize("backend_name", ["text", "table", "ocr", "docling", "vision"])
def test_every_backend_declares_its_parallelism(backend_name):
    from gpt_researcher.document.pdf import BACKENDS

    cls = BACKENDS[backend_name]
    assert isinstance(cls.max_workers, int) and cls.max_workers >= 1
    assert hasattr(cls, "page_limit")
    assert cls.timeout > 0
