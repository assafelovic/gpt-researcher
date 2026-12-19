"""An empty vector store must not be discarded by the constructor (#2502).

Some stores (e.g. Chroma) define ``__len__`` by document count, so an empty
store is falsy. ``GPTResearcher`` used truthiness to decide whether a store
was supplied, silently dropping an empty one: ingestion was skipped and
``report_source="langchain_vectorstore"`` later failed on ``None``.
"""

import gpt_researcher.agent as agent_module


class _FakeConfig:
    prompt_family = "default"
    embedding_provider = "test"
    embedding_model = "test"
    embedding_kwargs = {}
    mcp_strategy = "fast"

    def __init__(self, _config_path=None):
        pass

    def set_verbose(self, _verbose):
        pass


class _FakeVectorStore:
    """Mimics a store whose truthiness follows its document count."""

    def __init__(self, documents=0):
        self._documents = documents

    def __len__(self):
        return self._documents


def _stub_constructor_dependencies(monkeypatch):
    monkeypatch.setattr(agent_module, "Config", _FakeConfig)
    monkeypatch.setattr(agent_module, "get_prompt_family", lambda *_args: object())
    monkeypatch.setattr(agent_module, "get_retrievers", lambda *_args: [])
    monkeypatch.setattr(agent_module, "Memory", lambda *_args, **_kwargs: object())

    for name in (
        "ResearchConductor",
        "ReportGenerator",
        "ContextManager",
        "BrowserManager",
        "SourceCurator",
        "ImageGenerator",
    ):
        monkeypatch.setattr(agent_module, name, lambda *_args, **_kwargs: object())


def test_empty_vector_store_is_kept(monkeypatch):
    _stub_constructor_dependencies(monkeypatch)
    store = _FakeVectorStore(documents=0)
    assert not store  # falsy, like an empty Chroma collection

    researcher = agent_module.GPTResearcher(
        query="test", vector_store=store, verbose=False
    )

    assert researcher.vector_store is not None
    assert researcher.vector_store.vector_store is store


def test_populated_vector_store_is_kept(monkeypatch):
    _stub_constructor_dependencies(monkeypatch)
    store = _FakeVectorStore(documents=3)

    researcher = agent_module.GPTResearcher(
        query="test", vector_store=store, verbose=False
    )

    assert researcher.vector_store is not None
    assert researcher.vector_store.vector_store is store


def test_no_vector_store_stays_none(monkeypatch):
    _stub_constructor_dependencies(monkeypatch)

    researcher = agent_module.GPTResearcher(
        query="test", vector_store=None, verbose=False
    )

    assert researcher.vector_store is None
