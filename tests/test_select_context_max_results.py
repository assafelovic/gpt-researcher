"""select_context: an explicit max_results caps keyword ranking too (#2534).

Keyword ranking keeps its benchmarked KEYWORD_MAX_RESULTS budget when the
caller omits max_results, but an explicitly supplied limit must bound the
returned entries on every path, including the keyword fallback after an
embedding failure.
"""

import asyncio
from types import SimpleNamespace

import pytest

from gpt_researcher.context.select import select_context

QUERY = "battery cost"


def _pages(n, repeats):
    return [
        {
            "url": f"https://example.test/{i}",
            "title": f"Doc {i}",
            "raw_content": "battery cost per kWh analysis. " * repeats,
        }
        for i in range(n)
    ]


def _entries(context):
    return sum(1 for line in context.splitlines() if line.startswith("Source: "))


def _select(pages, mode="keyword", **kwargs):
    return asyncio.run(select_context(QUERY, pages, SimpleNamespace(context_filter=mode), **kwargs))


def test_keyword_mode_respects_explicit_max_results():
    pages = _pages(26, 15)
    assert _entries(_select(pages, max_results=1)) == 1
    assert _entries(_select(pages, max_results=2)) == 2
    assert _entries(_select(pages, max_results=10)) == 10


def test_keyword_mode_keeps_default_budget_when_limit_omitted():
    # 26 matching pages, no explicit limit: the keyword budget (25) applies,
    # not the 10 used by the other strategies.
    assert _entries(_select(_pages(26, 15))) == 25


def test_keyword_mode_explicit_limit_stays_within_keyword_budget():
    assert _entries(_select(_pages(26, 15), max_results=30)) == 25


def test_embedding_fallback_respects_explicit_max_results():
    def unavailable():
        raise RuntimeError("Embedding provider unavailable")

    context = _select(_pages(26, 15), mode="embeddings", embeddings=unavailable, max_results=1)
    assert _entries(context) == 1


def test_reducing_limit_never_increases_returned_entries():
    # Two short pages: max_results=2 takes the short-content path, while
    # max_results=1 falls through to keyword ranking. The smaller limit must
    # not return more entries than the larger one.
    pages = _pages(2, 100)
    assert _entries(_select(pages, max_results=2)) == 2
    assert _entries(_select(pages, max_results=1)) == 1
    assert _entries(_select(pages)) == 2


@pytest.mark.parametrize("limit,expected", [(0, 0), (1, 1), (2, 2), (-1, 0), (10, 3)])
def test_none_mode_respects_explicit_limits_and_reports_selected_pages(limit, expected):
    pages = _pages(3, 1)
    events = []
    context = _select(pages, mode="none", max_results=limit, on_selected=events.append)
    assert _entries(context) == expected
    assert events[0]["selected_chunks"] == expected
    assert [item["url"] for item in events[0]["selected"]] == [
        page["url"] for page in pages[:expected]
    ]


def test_none_mode_without_limit_keeps_all_full_pages():
    pages = _pages(12, 2000)
    pages[0]["raw_content"] += "END_OF_FIRST_PAGE"
    context = _select(pages, mode="none")
    assert _entries(context) == len(pages)
    assert "END_OF_FIRST_PAGE" in context


def test_none_mode_explicit_limit_keeps_selected_page_in_full():
    pages = _pages(2, 2000)
    pages[0]["raw_content"] += "END_OF_FIRST_PAGE"
    context = _select(pages, mode="none", max_results=1)
    assert _entries(context) == 1
    assert "END_OF_FIRST_PAGE" in context
    assert pages[1]["url"] not in context
