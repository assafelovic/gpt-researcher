"""The ``context_selected`` research observer event.

Offline: keyword and none need nothing, Jev runs against a stub client and
embeddings against a hashing model. Checks that the event says which filter
really ran, where each chosen chunk sits in its page, carries no page text,
and never changes the context or breaks research. When nothing is selected,
``reason_code`` and the counts say whether no documents arrived, the documents
were blank, or the filter kept none of their chunks.
"""

import asyncio
import contextlib
import json
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from langchain_core.embeddings import Embeddings

from gpt_researcher.context import compression, jev_filter
from gpt_researcher.context.retriever import _MAX_CONTENT_CHARS
from gpt_researcher.context.select import select_context
from gpt_researcher.prompts import PromptFamily
from gpt_researcher.skills import context_manager
from gpt_researcher.skills.context_manager import ContextManager
from gpt_researcher.skills.researcher import ResearchConductor

QUERY = "solid-state battery cost per kWh"
ANSWER = "Solid-state batteries cost about $400 per kWh in 2026, roughly three times lithium-ion cells. "
SECRET = "zzsecretbodyword"  # appears only in page bodies, never in a payload


def _filler(tag, n=12):
    return "".join(
        f"{SECRET} {tag} paragraph {i}: the committee met on Tuesday to discuss agenda item {i}. " * 6 + "\n\n"
        for i in range(n)
    )


PAGES = [
    {"url": "https://a.test", "title": "A", "raw_content": _filler("a")},
    {"url": "https://b.test", "title": "B", "raw_content": _filler("b", 4) + ANSWER * 6 + "\n\n" + _filler("b2", 4)},
    {"url": "https://c.test", "title": "C", "raw_content": _filler("c")},
]
# Long enough to be filtered, with nothing about the query.
OFF_TOPIC_PAGES = [PAGES[0], PAGES[2]]
SMALL_PAGES = [
    {"url": "https://s1.test", "title": "S1", "raw_content": f"{SECRET} short page one."},
    {"url": "https://s2.test", "title": "S2", "raw_content": ANSWER},
]


class HashingEmbeddings(Embeddings):
    """Deterministic hashed bag-of-words vectors, no model, key or network."""

    def _vec(self, text):
        vec = [0.0] * 64
        for token in text.lower().split():
            vec[sum(map(ord, token)) % 64] += 1.0
        return vec

    def embed_documents(self, texts):
        return [self._vec(t) for t in texts]

    def embed_query(self, text):
        return self._vec(text)


class StubJevClient(jev_filter.JevClient):
    """Scores chunks mentioning the answer highly, or raises like a dead API."""

    def __init__(self, fail=False):
        self.api_key, self.model, self.input_tokens, self.fail = "test", "jev-latest", 0, fail

    def session(self):
        return contextlib.nullcontext()

    async def score_relevance(self, client, query, passage):
        if self.fail:
            raise jev_filter.JevError("HTTP 503 from stub")
        return 3.0 if "$400" in passage else 0.5


class Recorder:
    """An observer that keeps what it was sent."""

    def __init__(self):
        self.events = []

    def __call__(self, event, **fields):
        self.events.append((event, fields))

    @property
    def selections(self):
        return [fields for event, fields in self.events if event == "context_selected"]


@pytest.fixture(autouse=True)
def _offline(monkeypatch):
    monkeypatch.delenv("TYPESAFE_API_KEY", raising=False)
    monkeypatch.delenv("COMPRESSION_THRESHOLD", raising=False)
    # The real estimate downloads a tiktoken encoding.
    monkeypatch.setattr(compression, "estimate_embedding_cost", lambda **kwargs: 0.0)


def _stub_jev(monkeypatch, fail=False):
    monkeypatch.setattr(jev_filter, "JevClient", lambda *a, **k: StubJevClient(fail=fail))


def _researcher(context_filter, observer=None, similarity_threshold=0.1):
    return SimpleNamespace(
        verbose=False,
        websocket=None,
        retrievers=[],
        cfg=SimpleNamespace(context_filter=context_filter, similarity_threshold=similarity_threshold),
        prompt_family=PromptFamily,
        add_costs=lambda cost: None,
        memory=SimpleNamespace(get_embeddings=HashingEmbeddings),
        research_observer=observer,
    )


def _research(context_filter, pages, observer=None):
    """Context from ContextManager, and the events the observer saw."""
    recorder = Recorder()
    manager = ContextManager(_researcher(context_filter, observer or recorder))
    context = asyncio.run(manager.get_similar_content_by_query(QUERY, pages))
    return context, recorder.selections


def _sub_query(context_filter, scraped, observer=None, **cfg):
    """Run ``_process_sub_query`` over ``scraped`` pages; only search and scraping are stubbed."""
    researcher = _researcher(context_filter, observer, **cfg)
    researcher.context_manager = ContextManager(researcher)
    conductor = ResearchConductor(researcher)
    conductor._scrape_data_by_urls = AsyncMock(return_value=scraped)
    return asyncio.run(conductor._process_sub_query(QUERY))


def _plain(context_filter, pages):
    """Context from select_context with no observer, exactly as before this event existed."""
    researcher = _researcher(context_filter)
    return asyncio.run(select_context(
        QUERY, pages, researcher.cfg, prompt_family=PromptFamily,
        cost_callback=researcher.add_costs, embeddings=researcher.memory.get_embeddings,
    ))


def _check_offsets(event, pages, context, cap=_MAX_CONTENT_CHARS):
    capped = {p["url"]: p["raw_content"][:cap] for p in pages}
    assert [s["rank"] for s in event["selected"]] == list(range(1, len(event["selected"]) + 1))
    for s in event["selected"]:
        assert s["start"] is not None
        chunk = capped[s["url"]][s["start"]:s["start"] + s["length"]]
        assert len(chunk) == s["length"]
        assert f"Content: {chunk}\n" in context


def _check_no_text(event):
    assert SECRET not in json.dumps(event)
    assert set(event) == {"query", "filter", "filter_used", "fallback_reason", "reason_code", "candidate_pages",
                          "candidate_chunks", "selected_chunks", "context_chars", "selected"}
    assert event["selected_chunks"] == len(event["selected"])
    assert (event["reason_code"] is None) == bool(event["selected"])
    for s in event["selected"]:
        assert set(s) == {"url", "rank", "start", "length", "score"}


def test_keyword_reports_ranked_chunks_with_offsets_and_scores():
    context, [event] = _research("keyword", PAGES)

    assert event["query"] == QUERY
    assert (event["filter"], event["filter_used"], event["fallback_reason"]) == ("keyword", "keyword", None)
    assert event["reason_code"] is None
    assert event["candidate_pages"] == 3
    assert event["candidate_chunks"] > event["selected_chunks"] > 0
    assert event["context_chars"] == len(context)
    assert event["selected"][0]["url"] == "https://b.test"
    scores = [s["score"] for s in event["selected"]]
    assert all(isinstance(s, float) for s in scores) and scores == sorted(scores, reverse=True)
    _check_offsets(event, PAGES, context)
    _check_no_text(event)


def test_none_reports_every_page_in_full_and_unscored():
    long_page = {"url": "https://long.test", "title": "L", "raw_content": "x" * (_MAX_CONTENT_CHARS + 500)}
    pages = PAGES + [long_page]
    context, [event] = _research("none", pages)

    assert (event["filter"], event["filter_used"], event["candidate_chunks"]) == ("none", "none", None)
    assert [s["url"] for s in event["selected"]] == [p["url"] for p in pages]
    assert all(s["start"] == 0 and s["score"] is None for s in event["selected"])
    assert event["selected"][-1]["length"] == len(long_page["raw_content"])
    _check_offsets(event, pages, context, cap=None)
    _check_no_text(event)


def test_none_selects_text_that_starts_after_the_embedding_cap():
    page = {"url": "https://late.test", "title": "L", "raw_content": " " * (_MAX_CONTENT_CHARS + 10) + ANSWER}
    context, [event] = _research("none", [page])

    assert ANSWER in context
    assert (event["reason_code"], event["selected_chunks"]) == (None, 1)


@pytest.mark.parametrize("context_filter", ["keyword", "jev", "embeddings", None])
def test_small_input_shortcut_is_reported(context_filter):
    context, [event] = _research(context_filter, SMALL_PAGES)

    assert event["filter"] == (context_filter or "auto")
    assert event["filter_used"] == "shortcut"
    assert event["fallback_reason"] is None
    assert [(s["url"], s["start"], s["score"]) for s in event["selected"]] == [
        ("https://s1.test", 0, None), ("https://s2.test", 0, None)]
    _check_offsets(event, SMALL_PAGES, context)
    _check_no_text(event)


@pytest.mark.parametrize("stubbed", [False, True], ids=["no-key", "client-raises"])
def test_jev_failure_reports_keyword_fallback(monkeypatch, stubbed):
    if stubbed:
        monkeypatch.setenv("TYPESAFE_API_KEY", "test")
        _stub_jev(monkeypatch, fail=True)
    context, [event] = _research("jev", PAGES)

    assert (event["filter"], event["filter_used"], event["fallback_reason"]) == ("jev", "keyword", "JevError")
    assert context == _plain("keyword", PAGES)
    _check_offsets(event, PAGES, context)


def test_jev_success_reports_jev_scores(monkeypatch):
    monkeypatch.setenv("TYPESAFE_API_KEY", "test")
    _stub_jev(monkeypatch)
    context, [event] = _research("auto", PAGES)

    assert (event["filter"], event["filter_used"], event["fallback_reason"]) == ("auto", "jev", None)
    assert event["selected"] and all(s["score"] == 3.0 and s["url"] == "https://b.test" for s in event["selected"])
    _check_offsets(event, PAGES, context)
    _check_no_text(event)


def test_embeddings_reports_similarity_scores():
    context, [event] = _research("embeddings", PAGES)

    assert (event["filter_used"], event["fallback_reason"], event["candidate_chunks"]) == ("embeddings", None, None)
    assert event["selected"] and all(isinstance(s["score"], float) for s in event["selected"])
    _check_offsets(event, PAGES, context)
    _check_no_text(event)


@pytest.mark.parametrize("context_filter,pages,jev", [
    ("keyword", PAGES, None), ("none", PAGES, None), ("keyword", SMALL_PAGES, None),
    ("embeddings", PAGES, None), ("jev", PAGES, "ok"), ("jev", PAGES, "fail"), ("jev", PAGES, None),
])
def test_context_is_byte_identical_with_and_without_observer(monkeypatch, context_filter, pages, jev):
    if jev:
        monkeypatch.setenv("TYPESAFE_API_KEY", "test")
        _stub_jev(monkeypatch, fail=jev == "fail")
    observed, events = _research(context_filter, pages)
    assert len(events) == 1
    assert observed == _plain(context_filter, pages)


@pytest.mark.parametrize("asynchronous", [False, True])
def test_observer_failure_does_not_break_research(asynchronous):
    if asynchronous:
        async def broken(event, **fields):
            raise RuntimeError("telemetry down")
    else:
        def broken(event, **fields):
            raise RuntimeError("telemetry down")

    context, _ = _research("keyword", PAGES, observer=broken)
    assert context == _plain("keyword", PAGES)


def test_failing_selection_callback_does_not_change_context():
    def broken(details):
        raise RuntimeError("boom")

    cfg = SimpleNamespace(context_filter="keyword")
    context = asyncio.run(select_context(QUERY, PAGES, cfg, on_selected=broken))
    assert context == _plain("keyword", PAGES)


def test_no_observer_means_no_selection_callback(monkeypatch):
    seen = {}

    async def fake_select_context(*args, **kwargs):
        seen.update(kwargs)
        return "ctx"

    monkeypatch.setattr(context_manager, "select_context", fake_select_context)
    researcher = _researcher("keyword")
    researcher.research_observer = None
    assert asyncio.run(ContextManager(researcher).get_similar_content_by_query(QUERY, PAGES)) == "ctx"
    assert seen["on_selected"] is None


def _zero_selected_by_jev(monkeypatch):
    monkeypatch.setenv("TYPESAFE_API_KEY", "test")
    _stub_jev(monkeypatch)  # scores every off-topic chunk below JEV_MIN_SCORE
    return {}


def _zero_selected_by_embeddings(monkeypatch):
    return {"similarity_threshold": 1.1}  # above any cosine similarity


@pytest.mark.parametrize("context_filter,setup", [
    ("jev", _zero_selected_by_jev), ("embeddings", _zero_selected_by_embeddings),
])
def test_zero_scraped_documents_differ_from_documents_with_zero_selected_chunks(monkeypatch, context_filter, setup):
    cfg = setup(monkeypatch)

    nothing_scraped, filtered_out = Recorder(), Recorder()
    assert not _sub_query(context_filter, [], nothing_scraped, **cfg)
    assert not _sub_query(context_filter, OFF_TOPIC_PAGES, filtered_out, **cfg)
    [no_documents], [none_selected] = nothing_scraped.selections, filtered_out.selections

    # Both sub-queries end with no context; the event says where it was lost.
    assert no_documents["query"] == none_selected["query"] == QUERY
    assert no_documents["context_chars"] == none_selected["context_chars"] == 0
    assert no_documents["selected_chunks"] == none_selected["selected_chunks"] == 0
    assert no_documents["selected"] == none_selected["selected"] == []

    assert no_documents["reason_code"] == "NO_DOCUMENTS"
    assert (no_documents["candidate_pages"], no_documents["candidate_chunks"]) == (0, 0)

    assert none_selected["reason_code"] == "NO_CHUNKS_SELECTED"
    assert none_selected["candidate_pages"] == len(OFF_TOPIC_PAGES)
    assert (none_selected["filter_used"], none_selected["fallback_reason"]) == (context_filter, None)
    if context_filter == "jev":
        assert none_selected["candidate_chunks"] > 0
    for event in (no_documents, none_selected):
        _check_no_text(event)


def test_sub_query_reports_selected_context():
    recorder = Recorder()
    context = _sub_query("keyword", PAGES, recorder)

    [event] = recorder.selections
    assert (event["reason_code"], event["candidate_pages"]) == (None, 3)
    assert event["selected_chunks"] > 0 and event["context_chars"] > 0
    assert context == _plain("keyword", PAGES).strip()


@pytest.mark.parametrize("scraped", [[], OFF_TOPIC_PAGES], ids=["no-documents", "documents"])
def test_sub_query_is_unchanged_without_an_observer(scraped):
    selections = []

    class SpyContextManager(ContextManager):
        async def get_similar_content_by_query(self, query, pages):
            selections.append(pages)
            return await super().get_similar_content_by_query(query, pages)

        async def report_no_documents(self, query):
            raise AssertionError("nothing to report without an observer")

    researcher = _researcher("keyword")
    researcher.context_manager = SpyContextManager(researcher)
    conductor = ResearchConductor(researcher)
    conductor._scrape_data_by_urls = AsyncMock(return_value=scraped)

    context = asyncio.run(conductor._process_sub_query(QUERY))
    # As before the event existed: selection runs only when something was scraped.
    assert selections == ([scraped] if scraped else [])
    assert context == (_plain("keyword", scraped).strip() if scraped else "")


@pytest.mark.parametrize("asynchronous", [False, True])
def test_no_documents_report_survives_a_failing_observer(asynchronous):
    if asynchronous:
        async def broken(event, **fields):
            raise RuntimeError("telemetry down")
    else:
        def broken(event, **fields):
            raise RuntimeError("telemetry down")

    assert _sub_query("keyword", [], broken) == ""


def test_no_documents_report_never_raises(monkeypatch):
    async def failing_select_context(*args, **kwargs):
        raise RuntimeError("boom")

    monkeypatch.setattr(context_manager, "select_context", failing_select_context)
    manager = ContextManager(_researcher("keyword", Recorder()))
    assert asyncio.run(manager.report_no_documents(QUERY)) is None


BLANK_PAGES = [{"url": f"https://blank{i}.test", "title": "", "raw_content": blank}
               for i, blank in enumerate(["", None, "   \n\t"])]
# Enough whitespace, and enough pages, to get past the small-input shortcut.
MANY_BLANK_PAGES = [{"url": f"https://blank{i}.test", "title": "", "raw_content": " " * 1000} for i in range(12)]


@pytest.mark.parametrize("context_filter,pages,used", [
    ("keyword", BLANK_PAGES, "shortcut"), ("none", BLANK_PAGES, "none"),
    ("keyword", MANY_BLANK_PAGES, "keyword"), ("embeddings", MANY_BLANK_PAGES, "embeddings"),
    ("jev", MANY_BLANK_PAGES, "jev"),
])
def test_blank_pages_report_no_content(monkeypatch, context_filter, pages, used):
    if context_filter == "jev":
        monkeypatch.setenv("TYPESAFE_API_KEY", "test")
        _stub_jev(monkeypatch)
    context, [event] = _research(context_filter, pages)

    assert (event["filter_used"], event["reason_code"]) == (used, "NO_CONTENT")
    assert (event["candidate_pages"], event["candidate_chunks"]) == (len(pages), 0)
    assert (event["selected_chunks"], event["selected"]) == (0, [])
    assert event["context_chars"] == len(context)
    assert context == _plain(context_filter, pages)
    _check_no_text(event)


def test_blank_page_among_content_is_not_counted_as_selected():
    pages = SMALL_PAGES + BLANK_PAGES[:1]
    _, [event] = _research("keyword", pages)

    assert (event["reason_code"], event["candidate_pages"], event["selected_chunks"]) == (None, 3, 2)
    assert [s["url"] for s in event["selected"]] == [p["url"] for p in SMALL_PAGES]


def test_fallback_is_reported_alongside_the_reason_code():
    # CONTEXT_FILTER=jev without a key: keyword ranking ran instead, over blank pages.
    _, [event] = _research("jev", MANY_BLANK_PAGES)

    assert (event["filter"], event["filter_used"], event["fallback_reason"]) == ("jev", "keyword", "JevError")
    assert (event["reason_code"], event["candidate_chunks"], event["selected_chunks"]) == ("NO_CONTENT", 0, 0)
