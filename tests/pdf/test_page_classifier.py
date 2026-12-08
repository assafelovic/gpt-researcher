"""Unit tests for page classification and backend selection. No fixture PDFs needed."""

import pytest

from gpt_researcher.document.pdf import BackendRegistry, PageClassifier, PageFeatures, PageType, TextBackend, Thresholds
from gpt_researcher.document.pdf.page_features import count_numeric_rows

from .synthetic_pdf import PROSE, build_pdf


def features(text_chars=3000, image_coverage=0.0, numeric_rows=0, graphics_coverage=None, math_share=0.0,
             mono_share=0.0, median_font_size=10.0, landscape=False, form_fields=0):
    return PageFeatures(
        text_chars=text_chars,
        image_coverage=image_coverage,
        numeric_rows=numeric_rows,
        graphics_coverage=image_coverage if graphics_coverage is None else graphics_coverage,
        math_share=math_share,
        mono_share=mono_share,
        median_font_size=median_font_size,
        landscape=landscape,
        form_fields=form_fields,
    )


# --- The rules, on measurements -------------------------------------------------------------------


@pytest.mark.parametrize(
    "page, expected",
    [
        (features(), PageType.TEXT),
        (features(text_chars=0), PageType.BLANK),
        (features(text_chars=0, image_coverage=1.0), PageType.SCANNED),
        (features(text_chars=12, image_coverage=0.8), PageType.SCANNED),  # a scan with a stray text label
        (features(text_chars=0, graphics_coverage=0.4), PageType.FIGURE),  # a drawing with no text
        (features(form_fields=4), PageType.FORM),
        (features(form_fields=1), PageType.TEXT),  # one field (e.g. a signature box) is not a form
        (features(text_chars=400, landscape=True, median_font_size=24), PageType.SLIDE),
        (features(landscape=True, median_font_size=10), PageType.TEXT),  # a rotated text page
        (features(text_chars=900, image_coverage=0.9), PageType.FIGURE),  # a picture with a caption
        (features(graphics_coverage=0.3), PageType.FIGURE),
        (features(graphics_coverage=0.1), PageType.TEXT),
        (features(numeric_rows=3), PageType.TABLE),
        (features(numeric_rows=2), PageType.TEXT),
        (features(math_share=0.12), PageType.MATH),
        (features(math_share=0.02), PageType.TEXT),  # a few inline symbols
        (features(mono_share=0.6), PageType.CODE),
        (features(mono_share=0.05), PageType.TEXT),  # URLs and e-mail addresses
    ],
)
def test_decide_applies_each_rule(page, expected):
    classification = PageClassifier().decide(page)

    assert classification.page_type is expected
    assert classification.features == page
    assert classification.reason


@pytest.mark.parametrize(
    "page, expected",
    [
        (features(text_chars=0, image_coverage=1.0, numeric_rows=5), PageType.SCANNED),  # scanned before table
        (features(form_fields=3, graphics_coverage=0.5), PageType.FORM),  # form before figure
        (features(landscape=True, median_font_size=24, graphics_coverage=0.5), PageType.SLIDE),  # slide before figure
        (features(graphics_coverage=0.5, numeric_rows=6), PageType.FIGURE),  # figure before table
        (features(numeric_rows=4, math_share=0.2), PageType.TABLE),  # table before math
        (features(math_share=0.2, mono_share=0.5), PageType.MATH),  # math before code
    ],
)
def test_decide_takes_the_first_matching_rule(page, expected):
    assert PageClassifier().decide(page).page_type is expected


def test_a_page_that_cannot_be_measured_is_text():
    classification = PageClassifier().decide(None)

    assert classification.page_type is PageType.TEXT
    assert classification.features is None


def test_thresholds_are_configurable():
    classifier = PageClassifier(Thresholds(min_numeric_rows=5, min_mono_share=0.1))

    assert classifier.decide(features(numeric_rows=4)).page_type is PageType.TEXT
    assert classifier.decide(features(mono_share=0.2)).page_type is PageType.CODE


def test_classify_never_raises_on_unreadable_bytes():
    classifications = PageClassifier().classify(b"not a pdf", page_count=2)

    assert [c.page_type for c in classifications] == [PageType.TEXT, PageType.TEXT]


def test_count_numeric_rows_reads_table_rows_but_not_prose():
    text = "\n".join(
        [
            "Model SQuAD 1.1 SQuAD 2.0",  # header: two numbers among words
            "BERTLARGE 84.1 90.9 79.0 81.8",
            "+ pretrain longer 160GB 8K 300K 94.4/88.7 90.0 96.1",  # units and slashed pairs
            "XLNetLARGE 86.3† 89.1†",  # only two numbers
            "In Proceedings of NAACL, pages 4171–4186, 2019.",  # a reference
            "Self-training methods such as ELMo (Peters et al., 2018), GPT (Radford et al., 2018)",
        ]
    )

    assert count_numeric_rows(text) == 2


# --- Measuring real (generated) pages, end to end -------------------------------------------------

BODY = [("Helvetica", PROSE, 10)] * 30


@pytest.mark.parametrize(
    "name, pdf, expected",
    [
        ("text", build_pdf(BODY), PageType.TEXT),
        ("blank", build_pdf(), PageType.BLANK),
        ("code", build_pdf([("Helvetica", "Listing 1: training loop", 10)] + [("Courier", "for step in range(num_steps):  loss = model(batch)", 9)] * 25), PageType.CODE),
        ("math", build_pdf(BODY[:20] + [("Symbol", "a b g d e q l m s S P W", 11)] * 12), PageType.MATH),
        ("slide", build_pdf([("Helvetica", "Results on GLUE", 36), ("Helvetica", "BERT improves every task", 24)], width=842, height=595), PageType.SLIDE),
        ("form", build_pdf([("Helvetica", "Application form", 12)], form_fields=3), PageType.FORM),
        ("figure", build_pdf(BODY[:8], rectangles=[(72, 100, 450, 400)]), PageType.FIGURE),
        ("table", build_pdf(BODY[:10] + [("Helvetica", "BERT 84.1 90.9 79.0 81.8", 10)] * 5), PageType.TABLE),
    ],
)
def test_classify_measures_generated_pages(name, pdf, expected):
    [classification] = PageClassifier().classify(pdf, page_count=1)

    assert classification.page_type is expected, f"{name}: {classification.reason} {classification.features}"


# --- Backend selection ----------------------------------------------------------------------------


class _Backend:
    def __init__(self, name, cost, handles, available=True):
        self.name, self.cost, self.handles, self._available = name, cost, frozenset(handles), available

    def is_available(self):
        return self._available

    def parse(self, pdf, pages):
        return []


def test_registry_picks_the_cheapest_available_backend():
    registry = BackendRegistry(
        [
            _Backend("heavy", 3, {PageType.TABLE}),
            _Backend("light", 1, {PageType.TABLE}),
            _Backend("missing", 0, {PageType.TABLE}, available=False),
            TextBackend(),
        ]
    )

    assert registry.select(PageType.TABLE).name == "light"


@pytest.mark.parametrize("page_type", [t for t in PageType if t is not PageType.TEXT])
def test_registry_falls_back_to_text_when_nothing_handles_a_type(page_type):
    assert BackendRegistry([TextBackend()]).select(page_type).name == "text"


def test_registry_without_a_text_backend_cannot_select():
    registry = BackendRegistry([_Backend("ocr", 2, {PageType.SCANNED})])

    with pytest.raises(LookupError):
        registry.select(PageType.TABLE)
