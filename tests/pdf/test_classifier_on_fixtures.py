"""The page classifier on its own, run on every PDF in tests/pdf/fixtures/.

No parsing backend is involved: each test reads the fixture's bytes and calls
PageClassifier().classify() directly.

- General checks run on every fixture, including PDFs added later.
- A fixture with a `<name>.expected.json` next to it (format:
  fixtures/expected.example.json) also has every page's type pinned, and its
  checksum checked. A fixture without one gets only the general checks.
"""

import hashlib
import time

import pytest

from gpt_researcher.document.pdf import PageClassifier, PageType

from .cases import EXPECTATIONS, FIXTURES, FIXTURES_DIR, cases, known, load_expectations
from .fetch_fixtures import SOURCES
from .synthetic_pdf import ALL_TYPES_PAGES

T = PageType

MAX_MS_PER_PAGE = 50  # measured: about 4 ms; generous so slow CI machines do not flake


def classify(fixture):
    return PageClassifier().classify(fixture.path.read_bytes(), fixture.page_count)


def describe(types: dict[int, PageType]) -> str:
    """'2:figure 5:table ...' for the pages that are not TEXT, readable in a failure message."""
    return " ".join(f"{i}:{t.value}" for i, t in sorted(types.items()) if t is not T.TEXT) or "all text"


# --- General checks, on every fixture -------------------------------------------------------------


@pytest.mark.parametrize("fixture", cases())
def test_every_page_gets_exactly_one_type_and_a_reason(fixture):
    classifications = classify(fixture)

    assert len(classifications) == fixture.page_count
    assert all(isinstance(c.page_type, PageType) for c in classifications)
    assert all(c.reason for c in classifications)
    assert all(c.features is not None for c in classifications), "every fixture page should be measurable"


@pytest.mark.parametrize("fixture", cases())
def test_pages_with_a_text_layer_are_not_scanned_or_blank(fixture):
    classifications = classify(fixture)

    wrong = {
        i: c.page_type
        for i, c in enumerate(classifications)
        if i not in fixture.pages_without_text and c.page_type in (T.SCANNED, T.BLANK)
    }
    assert not wrong, f"pages with text classified as {describe(wrong)}"


@pytest.mark.parametrize("fixture", cases(select=lambda f: bool(f.pages_without_text)))
def test_pages_without_a_text_layer_are_scanned_blank_or_figure(fixture):
    classifications = classify(fixture)

    wrong = {
        i: classifications[i].page_type
        for i in fixture.pages_without_text
        if classifications[i].page_type not in (T.SCANNED, T.BLANK, T.FIGURE)
    }
    assert not wrong, f"pages without text classified as {describe(wrong)}"


@pytest.mark.parametrize("fixture", cases())
def test_classification_is_deterministic(fixture):
    assert classify(fixture) == classify(fixture)


@pytest.mark.parametrize("fixture", cases())
def test_classification_is_cheap(fixture):
    started = time.perf_counter()
    classify(fixture)
    ms_per_page = (time.perf_counter() - started) * 1000 / max(1, fixture.page_count)

    assert ms_per_page < MAX_MS_PER_PAGE, f"{ms_per_page:.1f} ms per page"


# --- Exact page types, for fixtures with an expectations file --------------------------------------


def test_every_page_type_has_a_generated_example():
    assert {PageType(name) for name, _ in ALL_TYPES_PAGES} == set(PageType)


@pytest.mark.parametrize("name", sorted(EXPECTATIONS))
def test_fixture_with_expectations_is_present(name):
    if any(f.name == name for f in FIXTURES):
        return
    pytest.skip(f"{name} is not in {FIXTURES_DIR}; download it with: python tests/pdf/fetch_fixtures.py")


@pytest.mark.parametrize("fixture", cases(select=lambda f: known(f).sha256 is not None))
def test_fixture_is_the_pdf_its_expectations_describe(fixture):
    digest = hashlib.sha256(fixture.path.read_bytes()).hexdigest()

    assert digest == known(fixture).sha256, (
        f"{fixture.name} differs from the PDF its expectations were written for; "
        "update the expectations file, or get the original"
    )


@pytest.mark.parametrize("fixture", cases(select=lambda f: known(f).page_types is not None))
def test_every_page_has_the_expected_type(fixture):
    expected = known(fixture).page_types
    assert len(expected) == fixture.page_count, f"expectations cover {len(expected)} pages, the PDF has {fixture.page_count}"

    classifications = classify(fixture)
    actual = {i: c.page_type for i, c in enumerate(classifications)}

    mismatches = [
        f"page {i}: expected {expected[i].value}, got {actual[i].value} ({classifications[i].reason})"
        for i in range(fixture.page_count)
        if actual[i] is not expected[i]
    ]
    assert not mismatches, "\n".join(mismatches)


def test_the_example_expectations_file_is_valid():
    example = load_expectations(FIXTURES_DIR / "expected.example.json")

    assert example.page_types == {0: T.TEXT, 1: T.TABLE, 2: T.FIGURE}
    assert example.phrases == {0: "Text that must appear on page 0"}
