"""Concurrent sessions with the same query must not share a research ID.

``_generate_research_id`` derived the ID from the query and ``time.time()``
only, so two independent ``GPTResearcher`` instances with identical queries
that read the same clock value generated the same ID and shared the image
output directory derived from it.
"""

import time

from gpt_researcher.agent import GPTResearcher


def _researcher(query: str) -> GPTResearcher:
    # Bypass __init__ (config, providers, skills): the ID generator only
    # reads ``query`` and ``_research_id``.
    researcher = object.__new__(GPTResearcher)
    researcher.query = query
    researcher._research_id = ""
    return researcher


def test_same_query_same_clock_still_gets_unique_ids(monkeypatch):
    monkeypatch.setattr(time, "time", lambda: 1700000000.0)

    ids = {_researcher("What is the price of copper?")._generate_research_id() for _ in range(50)}

    assert len(ids) == 50


def test_research_id_is_stable_within_a_session():
    researcher = _researcher("What is the price of copper?")

    first = researcher._generate_research_id()

    assert researcher._generate_research_id() == first
    assert first.startswith("research_")
