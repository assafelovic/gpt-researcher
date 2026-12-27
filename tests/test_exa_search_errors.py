"""ExaSearch.search must return [] on API failures, not raise."""

from types import SimpleNamespace

from gpt_researcher.retrievers.exa.exa import ExaSearch


def test_search_swallows_client_errors(monkeypatch):
    searcher = ExaSearch.__new__(ExaSearch)
    searcher.query = "q"
    searcher.query_domains = None

    class Boom:
        def search(self, *a, **k):
            raise RuntimeError("api down")

    searcher.client = Boom()
    assert searcher.search() == []


def test_search_tolerates_missing_results_list():
    searcher = ExaSearch.__new__(ExaSearch)
    searcher.query = "q"
    searcher.query_domains = None

    class Ok:
        def search(self, *a, **k):
            return SimpleNamespace(results=None)

    searcher.client = Ok()
    assert searcher.search() == []


def test_search_normalizes_hits():
    searcher = ExaSearch.__new__(ExaSearch)
    searcher.query = "q"
    searcher.query_domains = None

    class Ok:
        def search(self, *a, **k):
            return SimpleNamespace(
                results=[
                    SimpleNamespace(url="https://a.example", text="body", summary=None),
                    SimpleNamespace(url=None, text="x", summary=None),
                    SimpleNamespace(url="https://b.example", text=None, summary="sum"),
                ]
            )

    searcher.client = Ok()
    assert searcher.search() == [
        {"href": "https://a.example", "body": "body"},
        {"href": "https://b.example", "body": "sum"},
    ]


def _record_search_options(**kwargs):
    searcher = ExaSearch.__new__(ExaSearch)
    searcher.query = "q"
    searcher.query_domains = None
    calls = []

    class Client:
        def search(self, query, **options):
            calls.append(options)
            return SimpleNamespace(results=[])

    searcher.client = Client()
    searcher.search(**kwargs)
    return calls[0]


def test_search_omits_use_autoprompt_by_default():
    # exa_py 2.x has no such argument and raises TypeError, which search() turns
    # into an empty result list.
    assert "use_autoprompt" not in _record_search_options()


def test_search_still_forwards_use_autoprompt_when_requested():
    assert _record_search_options(use_autoprompt=True)["use_autoprompt"] is True
