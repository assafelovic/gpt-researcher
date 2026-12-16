"""Decides what kind of page each page of a PDF is."""

import logging
from dataclasses import dataclass

from .models import PageClassification, PageFeatures, PageType
from .page_features import measure_pages

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class Thresholds:
    """Where each rule draws its line. Defaults set on the fixture PDFs (see DECISIONS.md §3)."""

    min_text_chars: int = 20  # below this, a page has no usable text layer
    min_scan_image_coverage: float = 0.5  # ...and if images cover this much, it is a scan
    blank_max_graphics: float = 0.02  # no text and less graphics than this: blank
    min_form_fields: int = 2
    min_slide_font_size: float = 16.0  # points, median; together with a landscape page
    min_figure_coverage: float = 0.25  # figures on fixtures: 0.29 to 1.0; text pages: under 0.07
    min_numeric_rows: int = 3  # tables on fixtures: 3 to 8 rows; other pages: 0
    min_math_share: float = 0.05  # fixtures (no equation-heavy pages): at most 0.024
    min_mono_share: float = 0.30  # fixtures (URLs, e-mail addresses): at most 0.052


class PageClassifier:
    """Labels each page with a PageType, from cheap measurements of the page.

    Rules, first match wins (most specific need first):
      BLANK    no text, no graphics, no form fields
      SCANNED  almost no text layer, and images cover most of the page
      FORM     fillable form fields
      SLIDE    landscape page with large type
      FIGURE   charts, diagrams or pictures cover a large part of the page
      TABLE    several lines made mostly of numbers (table rows)
      MATH     a notable share of characters in math fonts
      CODE     mostly monospaced characters
      TEXT     everything else

    Multi-column layout is not a type: pypdfium2 already reads columns in order.
    """

    def __init__(self, thresholds: Thresholds | None = None):
        self.thresholds = thresholds or Thresholds()

    def classify(self, pdf: bytes, page_count: int) -> list[PageClassification]:
        """One classification per page, in page order. Never raises: unmeasurable pages are TEXT."""
        try:
            features = measure_pages(pdf, page_count)
        except Exception as e:
            logger.warning(f"Could not measure the PDF's pages, treating them all as text: {e}")
            features = [None] * page_count
        return [self.decide(f) for f in features]

    def decide(self, f: PageFeatures | None) -> PageClassification:
        t = self.thresholds
        if f is None:
            return PageClassification(PageType.TEXT, None, "could not be measured")

        def decision(page_type: PageType, reason: str) -> PageClassification:
            return PageClassification(page_type, f, reason)

        if f.text_chars == 0 and f.graphics_coverage < t.blank_max_graphics and f.form_fields == 0:
            return decision(PageType.BLANK, "no text, no graphics")
        if f.text_chars < t.min_text_chars and f.image_coverage >= t.min_scan_image_coverage:
            return decision(PageType.SCANNED, f"{f.text_chars} text chars, {f.image_coverage:.0%} image")
        if f.form_fields >= t.min_form_fields:
            return decision(PageType.FORM, f"{f.form_fields} form fields")
        if f.landscape and f.median_font_size >= t.min_slide_font_size:
            return decision(PageType.SLIDE, f"landscape, {f.median_font_size:.0f}pt median type")
        if f.graphics_coverage >= t.min_figure_coverage:
            return decision(PageType.FIGURE, f"{f.graphics_coverage:.0%} graphics")
        if f.numeric_rows >= t.min_numeric_rows:
            return decision(PageType.TABLE, f"{f.numeric_rows} numeric rows")
        if f.math_share >= t.min_math_share:
            return decision(PageType.MATH, f"{f.math_share:.0%} math-font chars")
        if f.mono_share >= t.min_mono_share:
            return decision(PageType.CODE, f"{f.mono_share:.0%} monospaced chars")
        return decision(PageType.TEXT, f"{f.text_chars} text chars")
