"""Plain data passed between the PDF engine's components.

Everything here is a frozen dataclass: components hand these to each other,
and nothing mutates them on the way.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum


@dataclass(frozen=True)
class DocumentInfo:
    """Document-level facts, read once before any page is parsed."""

    page_count: int
    title: str = ""
    author: str = ""


class PageType(str, Enum):
    """What kind of page this is, as far as parsing is concerned."""

    TEXT = "text"  # a page whose text layer can be read as it is
    TABLE = "table"  # has a text layer, but holds tables whose structure plain text loses
    SCANNED = "scanned"  # no usable text layer, mostly image: needs OCR
    BLANK = "blank"  # nothing on it: no text, no graphics, no form fields
    FORM = "form"  # fillable form fields, whose values live outside the page text
    SLIDE = "slide"  # a presentation slide: landscape, large type, little text
    FIGURE = "figure"  # charts, diagrams or pictures cover a large part of the page
    MATH = "math"  # dense equations, drawn in math fonts that plain text scrambles
    CODE = "code"  # mostly monospaced listings, where line breaks and indentation matter


@dataclass(frozen=True)
class PageFeatures:
    """Cheap measurements of one page, taken by the classifier before any parsing."""

    text_chars: int  # non-whitespace characters in the text layer
    image_coverage: float  # share of the page area covered by images, 0 to 1
    numeric_rows: int  # text lines made mostly of numbers (table rows)
    graphics_coverage: float = 0.0  # share of the page covered by images and drawings, 0 to 1
    math_share: float = 0.0  # share of characters drawn in math fonts (CMMI, CMSY, STIX Math...)
    mono_share: float = 0.0  # share of characters drawn in monospaced fonts (Courier, CMTT...)
    median_font_size: float = 0.0  # in points, weighted by characters
    landscape: bool = False  # wider than tall, as displayed
    form_fields: int = 0  # fillable form fields (widget annotations)


@dataclass(frozen=True)
class PageClassification:
    """The classifier's verdict on one page, with the measurements and reason behind it."""

    page_type: PageType
    features: PageFeatures | None  # None when the page could not be measured
    reason: str  # short, human-readable: shown in logs


@dataclass(frozen=True)
class PagePlan:
    """The routing decision for one page: what it is and which backend parses it."""

    index: int  # 0-based page number
    page_type: PageType
    backend: str  # name of the backend chosen for this page
    reason: str = ""  # why the classifier chose page_type


@dataclass(frozen=True)
class Batch:
    """Consecutive pages that go to the same backend in one call."""

    backend: str
    pages: tuple[int, ...]


@dataclass(frozen=True)
class PageResult:
    """The parsed content of one page."""

    index: int
    content: str
    backend: str  # name of the backend that produced the content


@dataclass(frozen=True)
class ParsedPDF:
    """A parsed document: its info plus every page's result, in page order."""

    source: str
    info: DocumentInfo
    pages: tuple[PageResult, ...]
