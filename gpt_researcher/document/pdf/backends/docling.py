"""Docling: layout models for the pages plain text gets wrong (the middle tier).

Docling (MIT code; IBM's layout and TableFormer models, Apache-2.0/MIT) runs on
the machine, with no per-page cost: slower than text extraction (seconds a page
on CPU) but far cheaper than a vision LLM. It finds the page layout with a
model, rebuilds table structure (TableFormer, ruled or not), keeps code blocks,
reads form fields, and with formula enrichment turns equations into LaTeX.
The page comes back as Markdown.

Optional and heavy (it pulls in PyTorch):

    uv sync --extra pdf-docling     (or: pip install "gpt-researcher[pdf-docling]")

The models are a dependency too: download them once with
`uv run docling-tools models download` (to ~/.cache/docling/models, found on its
own), or set DOCLING_ARTIFACTS_PATH to another folder. Until they are on disk
the backend is unavailable, so Docling never downloads models in the middle of
a research run.

OCR is off here: scanned pages have their own backend.
"""

from gpt_researcher.document.pdf.models import PageType


import io
import logging
import os
import threading
from pathlib import Path
from typing import Any, Sequence

from ..deadline import out_of_time
from ..models import PageResult, PageType
from .availability import AVAILABLE, Availability, require_packages, unavailable

logger = logging.getLogger(__name__)

_DOWNLOAD = "uv run docling-tools models download"
# Folders `docling-tools models download` creates (repo id with "/" as "--"), for the models this backend runs.
_LAYOUT_AND_TABLE_MODELS = ("docling-project--docling-layout-heron", "docling-project--docling-models")
_FORMULA_MODEL = "docling-project--CodeFormulaV2"


class DoclingBackend:
    name = "docling"
    cost = 5  # seconds per page on CPU: above table/OCR, far below a vision LLM
    handles = frozenset[PageType]({PageType.TABLE, PageType.MATH, PageType.CODE, PageType.FORM, PageType.SLIDE})
    max_workers = 1  # its models are shared and use every core
    page_limit = None
    timeout = 60.0  # seconds a page before giving up on it (seconds a page normally, on CPU)

    def __init__(self, formulas: bool = True):
        """formulas: turn equations into LaTeX (an extra model; slower)."""
        self.formulas = formulas
        self._converter: Any = None
        self._lock = threading.Lock()  # one conversion at a time: the models are shared

    def is_available(self) -> Availability:
        """Docling is installed and its models are on disk: no surprise download in the middle of a research run."""
        packages = require_packages("docling", install="uv sync --extra pdf-docling")
        if not packages:
            return packages
        folder = _models_folder()
        if folder is None:
            return unavailable(f"Docling's models are not downloaded (run: {_DOWNLOAD}, or set DOCLING_ARTIFACTS_PATH)")
        if not Path(folder).is_dir():
            return unavailable(f"DOCLING_ARTIFACTS_PATH={folder} is not a folder")
        missing = [name for name in self._models_needed() if not _has_files(Path(folder) / name)]
        if missing:
            return unavailable(f"models missing from {folder}: {', '.join(missing)} (run: {_DOWNLOAD})")
        return AVAILABLE

    def _models_needed(self) -> tuple[str, ...]:
        return _LAYOUT_AND_TABLE_MODELS + ((_FORMULA_MODEL,) if self.formulas else ())

    def parse(self, pdf: bytes, pages: Sequence[int]) -> list[PageResult]:
        """Converts each run of consecutive pages in one Docling call, then splits it by page.

        Raises if Docling fails, so the engine moves these pages to their next backend.
        """
        content: dict[int, str] = {}
        for first, last in _runs(pages):
            if out_of_time():  # over budget: the runs not converted come back empty
                content.update({index: "" for index in range(first, last + 1)})
                continue
            document = self._convert(pdf, first, last)
            for index in range(first, last + 1):
                content[index] = document.export_to_markdown(page_no=index + 1).strip()
        return [PageResult(index=i, content=content[i], backend=self.name) for i in pages]

    def _convert(self, pdf: bytes, first: int, last: int):
        from docling.datamodel.base_models import ConversionStatus
        from docling_core.types.io import DocumentStream

        with self._lock:
            result = self._get_converter().convert(
                DocumentStream(name="document.pdf", stream=io.BytesIO(pdf)),
                page_range=(first + 1, last + 1),  # Docling counts pages from 1, inclusive
                raises_on_error=False,
            )
        if result.status not in (ConversionStatus.SUCCESS, ConversionStatus.PARTIAL_SUCCESS):
            raise RuntimeError(f"Docling could not convert pages {first + 1}-{last + 1}: {result.status}")
        return result.document

    def _get_converter(self):
        """Built once, on first use: loading the models takes seconds.

        Checks availability again, so a backend used directly (not through the
        registry) can never make Docling download its models: without them it raises,
        and the engine moves the pages to their next backend.
        """
        if self._converter is None:
            status = self.is_available()
            if not status:
                raise RuntimeError(f"Docling cannot run: {status.reason}")
            from docling.datamodel.base_models import InputFormat
            from docling.datamodel.pipeline_options import PdfPipelineOptions
            from docling.document_converter import DocumentConverter, PdfFormatOption

            options = PdfPipelineOptions(
                do_ocr=False,
                do_table_structure=True,
                do_formula_enrichment=self.formulas,
                artifacts_path=_models_folder(),
            )
            self._converter = DocumentConverter(
                format_options={InputFormat.PDF: PdfFormatOption(pipeline_options=options)}
            )
        return self._converter


def _runs(pages: Sequence[int]) -> list[tuple[int, int]]:
    """Consecutive page indexes as (first, last) runs: [2, 3, 4, 7] → [(2, 4), (7, 7)]."""
    runs: list[list[int]] = []
    for index in sorted(pages):
        if runs and index == runs[-1][1] + 1:
            runs[-1][1] = index
        else:
            runs.append([index, index])
    return [(a, b) for a, b in runs]


def _models_folder() -> str | None:
    """Where Docling's models are on disk, if they were downloaded ahead of time.

    DOCLING_ARTIFACTS_PATH if set, else the folder `docling-tools models download`
    writes to (~/.cache/docling/models) if it exists, else None.
    """
    configured = os.getenv("DOCLING_ARTIFACTS_PATH")
    if configured:
        return os.path.expanduser(configured)  # checked by is_available(), even if it does not exist
    default = Path.home() / ".cache" / "docling" / "models"
    return str(default) if default.is_dir() else None


def _has_files(folder: Path) -> bool:
    return folder.is_dir() and any(folder.iterdir())
