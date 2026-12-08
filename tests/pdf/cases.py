"""Fixtures, expectations and fake HTTP clients for the PDF integration tests.

Two kinds of fixture, nothing else:
- generated: a PDF built in code with one page of each type (synthetic_pdf.py),
  always present, so a fresh clone tests every flow with no setup;
- downloaded: the BERT and RoBERTa papers (`python tests/pdf/fetch_fixtures.py`),
  used when present, skipped with a message when not.
Other PDFs in tests/pdf/fixtures/ are ignored; to try your own PDF, use the scripts
in tests/pdf/examples/. What a test expects of a fixture comes from two places:

- a probe with pypdf, independent of the engine's main extractor (pypdfium2):
  the page count and which pages have no text layer. Every fixture gets this.
- an optional expectations file next to the PDF, `<name>.expected.json` (format:
  fixtures/expected.example.json): page types, title, phrases on given pages and
  the PDF's checksum, checked only for the files that have one.
"""

import atexit
import json
import shutil
import tempfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable

import pypdf
import pytest

from gpt_researcher.document.pdf import OcrBackend

from gpt_researcher.document.pdf import PageType

from .fetch_fixtures import SOURCES as DOWNLOADED
from .synthetic_pdf import ALL_TYPES_PAGES, SCANNED_TEXT, build_document

FIXTURES_DIR = Path(__file__).parent / "fixtures"
GENERATED_DIR = Path(tempfile.mkdtemp(prefix="gptr-pdf-fixtures-"))  # removed when the test run ends
atexit.register(shutil.rmtree, GENERATED_DIR, ignore_errors=True)

# The engine OCRs scanned pages when RapidOCR is installed (uv sync --extra pdf-ocr).
OCR_AVAILABLE = OcrBackend().is_available()
NEEDS_OCR = pytest.mark.xfail(strict=True, reason="OCR not installed: pages without a text layer stay empty")


@dataclass(frozen=True)
class Fixture:
    name: str
    path: Path
    page_count: int
    pages_without_text: tuple[int, ...]  # pages pypdf finds no text on (scans, image-only pages, blank pages)
    pages_needing_ocr: tuple[int, ...] = ()  # pages without text that hold an image (scans)

    @property
    def pages_left_empty(self) -> tuple[int, ...]:
        """Pages the engine returns no text for: those without text, minus the scans if OCR is installed."""
        if not OCR_AVAILABLE:
            return self.pages_without_text
        return tuple(i for i in self.pages_without_text if i not in self.pages_needing_ocr)

    @property
    def text_page_count(self) -> int:
        """Pages the engine returns text for."""
        return self.page_count - len(self.pages_left_empty)

    @property
    def has_text(self) -> bool:
        return self.text_page_count > 0


@dataclass(frozen=True)
class Expectations:
    """What a fixture's <name>.expected.json says about it. Every field is optional."""

    sha256: str | None = None  # checksum of the PDF these expectations describe
    title: str | None = None  # expected PDF metadata title
    phrases: dict[int, str] = field(default_factory=dict)  # page index -> text that must appear on it
    page_types: dict[int, PageType] | None = None  # every page's type; None if the file gives no page types


def load_expectations(path: Path) -> Expectations:
    """Read a <name>.expected.json. Keys starting with "_" are comments; page types not listed are "text"."""
    data = {k: v for k, v in json.loads(path.read_text()).items() if not k.startswith("_")}
    unknown = set(data) - {"sha256", "pages", "title", "phrases", "page_types"}
    if unknown:
        raise ValueError(f"{path.name}: unknown keys {sorted(unknown)}")
    page_types = None
    if "page_types" in data:
        if "pages" not in data:
            raise ValueError(f"{path.name}: page_types needs a page count in \"pages\"")
        page_types = {i: PageType.TEXT for i in range(data["pages"])}
        for type_name, pages in data["page_types"].items():
            page_types.update({i: PageType(type_name) for i in pages})
    return Expectations(
        sha256=data.get("sha256"),
        title=data.get("title"),
        phrases={int(page): phrase for page, phrase in data.get("phrases", {}).items()},
        page_types=page_types,
    )


def _expectations_on_disk() -> dict[str, Expectations]:
    """PDF file name -> its expectations, for the downloaded papers' <name>.expected.json files."""
    return {
        name: load_expectations(FIXTURES_DIR / name.replace(".pdf", ".expected.json"))
        for name in DOWNLOADED
        if (FIXTURES_DIR / name.replace(".pdf", ".expected.json")).exists()
    }


def _probe(path: Path) -> Fixture:
    reader = pypdf.PdfReader(path)
    empty = tuple(i for i, page in enumerate(reader.pages) if not (page.extract_text() or "").strip())
    return Fixture(
        name=path.name,
        path=path,
        page_count=len(reader.pages),
        pages_without_text=empty,
        pages_needing_ocr=tuple(i for i in empty if _has_image(reader.pages[i])),
    )


def _has_image(page) -> bool:
    try:
        return len(page.images) > 0
    except Exception:
        return False


def _generate_fixtures() -> list[Path]:
    """PDFs built in code, so every clone has fixtures to test with (the real ones are not committed)."""
    path = GENERATED_DIR / "generated-all-page-types.pdf"
    path.write_bytes(build_document([page for _, page in ALL_TYPES_PAGES]))
    return [path]


FIXTURES = [_probe(FIXTURES_DIR / name) for name in DOWNLOADED if (FIXTURES_DIR / name).exists()] + [
    _probe(path) for path in _generate_fixtures()
]
MISSING_DOWNLOADS = [name for name in DOWNLOADED if not (FIXTURES_DIR / name).exists()]

EXPECTATIONS = _expectations_on_disk()
EXPECTATIONS["generated-all-page-types.pdf"] = Expectations(
    # page 8 is a scan: its words come only from OCR
    phrases={0: "Language model pretraining", 4: "for step in range", **({8: SCANNED_TEXT[0]} if OCR_AVAILABLE else {})},
    page_types={i: PageType(name) for i, (name, _) in enumerate(ALL_TYPES_PAGES)},
)


def known(fixture: Fixture) -> Expectations:
    """The fixture's expectations; empty if it has no expectations file."""
    return EXPECTATIONS.get(fixture.name, Expectations())


def cases(
    select: Callable[[Fixture], bool] = lambda f: True,
    expect_failure: Callable[[Fixture], bool] = lambda f: False,
) -> list:
    """pytest parameters for the fixtures matching `select`; without OCR, those matching `expect_failure` are marked NEEDS_OCR.

    With no matching PDF, a single skipped parameter stands in, so the test shows as skipped, not missing.
    """
    chosen = [f for f in FIXTURES if select(f)]
    if not chosen:
        return [pytest.param(None, marks=pytest.mark.skip(reason=f"no matching PDFs in {FIXTURES_DIR}"))]
    return [pytest.param(f, id=f.name, marks=[NEEDS_OCR] if expect_failure(f) and not OCR_AVAILABLE else []) for f in chosen]


class FakeStreamingResponse:
    """Stands in for a `requests` response opened with stream=True (what PDFScraper uses)."""

    def __init__(self, body: bytes):
        self.body = body

    def raise_for_status(self):
        return None

    def iter_content(self, chunk_size=8192):
        for start in range(0, len(self.body), chunk_size):
            yield self.body[start : start + chunk_size]


class FakeAiohttpSession:
    """Stands in for aiohttp.ClientSession (what OnlineDocumentLoader uses), serving fixed bytes."""

    def __init__(self, body: bytes):
        self.body = body

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        return False

    def get(self, url, **kwargs):
        return _FakeAiohttpResponse(self.body)


class _FakeAiohttpResponse:
    status = 200
    headers: dict = {}

    def __init__(self, body: bytes):
        self.body = body

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        return False

    async def read(self):
        return self.body
