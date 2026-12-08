"""The vision backend (with a fake model: no network, no key) and the engine's fallback ladder."""

from dataclasses import dataclass, field

import pytest

from gpt_researcher.document.pdf import (
    BackendRegistry,
    PageClassification,
    PageResult,
    PageType,
    PDFEngine,
    TextBackend,
    VisionBackend,
)

from .synthetic_pdf import PROSE, Page, build_document, build_pdf


# --- Vision backend -----------------------------------------------------------------


@dataclass
class FakeReply:
    content: object


@dataclass
class FakeModel:
    """Stands in for the LangChain chat model; records what it was sent."""

    reply: object = "# Page read by the model"
    fail_on_call: int | None = None
    calls: list = field(default_factory=list)

    def invoke(self, messages):
        self.calls.append(messages)
        if self.fail_on_call == len(self.calls):
            raise TimeoutError("model timed out")
        return FakeReply(self.reply)


def vision_with(model, **kwargs) -> VisionBackend:
    backend = VisionBackend(**kwargs)
    backend._model = model
    return backend


def test_off_unless_switched_on(monkeypatch):
    monkeypatch.delenv("PDF_VISION_BACKEND", raising=False)
    assert not vision_with(FakeModel()).is_available()


def test_unavailable_without_a_token(monkeypatch):
    monkeypatch.setenv("PDF_VISION_BACKEND", "true")
    monkeypatch.setenv("PDF_VISION_LLM", "openai:gpt-4o")
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    assert not VisionBackend().is_available()


def test_available_when_switched_on_with_a_model(monkeypatch):
    monkeypatch.setenv("PDF_VISION_BACKEND", "true")
    assert vision_with(FakeModel()).is_available()


def test_sends_the_page_as_an_image_and_returns_the_reply():
    model = FakeModel()
    [result] = vision_with(model).parse(build_pdf([("Helvetica", PROSE, 10)]), [0])
    assert result == PageResult(index=0, content="# Page read by the model", backend="vision")
    [message] = model.calls[0]
    image = next(block for block in message.content if block["type"] == "image_url")
    assert image["image_url"]["url"].startswith("data:image/png;base64,")


def test_reply_as_content_blocks():
    [result] = vision_with(FakeModel(reply=[{"type": "text", "text": "a"}, {"type": "text", "text": "b"}])).parse(
        build_pdf([("Helvetica", PROSE, 10)]), [0]
    )
    assert result.content == "ab"


def test_a_failed_call_leaves_only_that_page_empty():
    pdf = build_document([Page(lines=[("Helvetica", PROSE, 10)])] * 2)
    results = vision_with(FakeModel(fail_on_call=1)).parse(pdf, [0, 1])
    assert [r.content for r in results] == ["", "# Page read by the model"]


def test_page_limit_caps_the_pages_of_one_document_even_when_split_across_workers(monkeypatch):
    monkeypatch.setenv("PDF_VISION_BACKEND", "true")
    pdf = build_document([Page(lines=[("Helvetica", PROSE, 10)])] * 6)
    model = FakeModel()
    vision = vision_with(model, page_limit=2)
    text = Fake("text", 0, {PageType.TEXT})  # reads nothing: every page climbs to vision
    engine = PDFEngine(FixedClassifier([PageType.SCANNED] * 6), BackendRegistry([text, vision]))
    pages = engine.parse(pdf, "test.pdf").pages
    assert len(model.calls) == 2  # not 2 per worker
    assert sum(1 for p in pages if p.content) == 2


# --- Fallback ladder ----------------------------------------------------------------


class Fake:
    """A backend that returns fixed text per page, or raises; records the pages it was given."""

    def __init__(self, name, cost, handles, text=None, raises=False):
        self.name, self.cost, self.handles = name, cost, frozenset(handles)
        self.text = text or {}
        self.raises = raises
        self.calls = []

    def is_available(self):
        return True

    def parse(self, pdf, pages):
        self.calls.append(list(pages))
        if self.raises:
            raise RuntimeError("backend crashed")
        return [PageResult(index=i, content=self.text.get(i, ""), backend=self.name) for i in pages]


class FixedClassifier:
    def __init__(self, types):
        self.types = types

    def classify(self, pdf, page_count):
        return [PageClassification(page_type=t, features=None, reason="test") for t in self.types]


PDF = build_document([Page(lines=[("Helvetica", PROSE, 10)])] * 4)


def run(types, backends):
    engine = PDFEngine(FixedClassifier(types), BackendRegistry(backends))
    return {p.index: (p.backend, p.content) for p in engine.parse(PDF, "test.pdf").pages}


def test_ladder_order():
    text, table, vision = Fake("text", 0, {PageType.TEXT}), Fake("table", 1, {PageType.TABLE}), Fake("vision", 100, set(PageType))
    registry = BackendRegistry([vision, table, text])  # order given does not matter
    assert [b.name for b in registry.ladder(PageType.TABLE)] == ["table", "text", "vision"]
    assert [b.name for b in registry.ladder(PageType.FIGURE)] == ["text", "vision"]
    assert registry.select(PageType.FIGURE).name == "text"


def test_only_failed_pages_reach_vision():
    text = Fake("text", 0, {PageType.TEXT}, text={0: "one", 2: "three", 3: ""})
    vision = Fake("vision", 100, set(PageType), text={1: "two by vision"})
    pages = run([PageType.TEXT, PageType.SCANNED, PageType.TEXT, PageType.BLANK], [text, vision])
    assert pages == {0: ("text", "one"), 1: ("vision", "two by vision"), 2: ("text", "three"), 3: ("text", "")}
    assert vision.calls == [[1]]  # the blank page is empty on purpose: not escalated


def test_a_crashing_backend_falls_to_the_next_rung():
    table = Fake("table", 1, {PageType.TABLE}, raises=True)
    text = Fake("text", 0, {PageType.TEXT}, text={0: "a", 1: "b"})
    assert run([PageType.TABLE, PageType.TABLE], [text, table]) == {0: ("text", "a"), 1: ("text", "b")}


def test_without_vision_a_failed_page_stays_empty():
    text = Fake("text", 0, {PageType.TEXT})
    assert run([PageType.SCANNED], [text]) == {0: ("text", "")}


def test_when_every_rung_fails_the_first_result_is_kept():
    text = Fake("text", 0, {PageType.TEXT})
    vision = Fake("vision", 100, set(PageType))
    assert run([PageType.SCANNED], [text, vision]) == {0: ("text", "")}


def test_get_engine_keeps_vision_off_by_default(monkeypatch):
    from gpt_researcher.document.pdf import get_engine

    monkeypatch.delenv("PDF_VISION_BACKEND", raising=False)
    get_engine.cache_clear()
    try:
        names = [b.name for b in get_engine().registry.ladder(PageType.SCANNED)]
        assert "vision" not in names and names[-1] == "text"
    finally:
        get_engine.cache_clear()


# --- Availability --------------------------------------------------------------------


def test_registry_logs_why_a_backend_is_dropped(caplog):
    from gpt_researcher.document.pdf.backends import unavailable

    class NeedsModels(Fake):
        def is_available(self):
            return unavailable("models not downloaded (run: download-models)")

    with caplog.at_level("INFO"):
        registry = BackendRegistry([Fake("text", 0, {PageType.TEXT}), NeedsModels("heavy", 5, {PageType.TABLE})])
    assert [b.name for b in registry.ladder(PageType.TABLE)] == ["text"]
    assert "'heavy' not used: models not downloaded (run: download-models)" in caplog.text


def test_a_crashing_availability_check_drops_only_that_backend():
    class Broken(Fake):
        def is_available(self):
            raise OSError("cannot stat models folder")

    registry = BackendRegistry([Fake("text", 0, {PageType.TEXT}), Broken("heavy", 5, {PageType.TABLE})])
    assert [b.name for b in registry.ladder(PageType.TABLE)] == ["text"]


def test_vision_says_why_it_is_off(monkeypatch):
    monkeypatch.delenv("PDF_VISION_BACKEND", raising=False)
    assert "PDF_VISION_BACKEND=true" in VisionBackend().is_available().reason


# --- PDF_BACKENDS: choosing which backends may run ---------------------------------------


@pytest.fixture
def fresh_engine(monkeypatch):
    from gpt_researcher.document.pdf import get_engine

    monkeypatch.delenv("PDF_VISION_BACKEND", raising=False)
    get_engine.cache_clear()
    yield get_engine
    get_engine.cache_clear()


def test_pdf_backends_text_only_is_the_old_extractor(fresh_engine, monkeypatch):
    monkeypatch.setenv("PDF_BACKENDS", "text")
    assert fresh_engine().registry.in_use == ["text"]


def test_pdf_backends_always_keeps_text_and_ignores_unknown_names(fresh_engine, monkeypatch, caplog):
    monkeypatch.setenv("PDF_BACKENDS", "table, nonsense")
    assert fresh_engine().registry.in_use == ["text", "table"]
    assert "nonsense" in caplog.text


def test_pdf_backends_unset_allows_everything_that_can_run(fresh_engine, monkeypatch):
    monkeypatch.delenv("PDF_BACKENDS", raising=False)
    assert {"text", "table"} <= set(fresh_engine().registry.in_use)


# --- Vision is an ordinary backend in the list ------------------------------------------


def test_a_backend_for_every_type_comes_after_text_whatever_its_cost():
    text = Fake("text", 0, {PageType.TEXT})
    table = Fake("table", 5, {PageType.TABLE})
    cheap_generalist = Fake("anything", 1, set(PageType))  # cheaper than table, but handles every type
    registry = BackendRegistry([cheap_generalist, table, text])
    assert [b.name for b in registry.ladder(PageType.TABLE)] == ["table", "text", "anything"]
    assert [b.name for b in registry.ladder(PageType.TEXT)] == ["text", "anything"]


def test_get_engine_lists_vision_with_the_others(fresh_engine, monkeypatch):
    from gpt_researcher.document.pdf import BACKENDS

    assert "vision" in BACKENDS
    monkeypatch.setattr(VisionBackend, "is_available", lambda self: True)
    monkeypatch.setenv("PDF_BACKENDS", "text,vision")
    registry = fresh_engine().registry
    assert registry.in_use == ["text", "vision"]
    assert [b.name for b in registry.ladder(PageType.SCANNED)] == ["text", "vision"]


def test_get_engine_leaves_vision_out_until_it_is_available(fresh_engine, monkeypatch):
    monkeypatch.delenv("PDF_BACKENDS", raising=False)  # every backend allowed; vision is switched off
    assert "vision" not in fresh_engine().registry.in_use
