"""Tables: turns borderless tables of numbers into Markdown tables.

Plain text extraction keeps a table's numbers but loses its columns, so a row
such as "BERTLARGE 84.1 90.9 79.0 81.8" no longer says which number belongs to
which column. This backend reads the page with PDFium as the text backend does,
then, for each table it finds, puts the cells back in their columns:

1. Find the table: a run of nearby, mostly-numeric lines in the same column of
   the page, plus up to 3 header lines just above it.
2. Find its columns: PDFium gives each character's position, so the words of
   the numeric rows give the column positions (the gaps between them).
3. Put every word of the table in the column it sits in. A line that is a
   single phrase, such as "Single models on dev", stays in one cell.
4. Replace the table's lines in the page text with a Markdown table.

The rest of the page keeps its text, and a page with no table found reads
exactly as it would with the text backend. Needs only pypdfium2 (a core
dependency); it does not handle ruled tables of words, or tables split across pages.

"""

from gpt_researcher.document.pdf.models import PageType


import logging
import re
from dataclasses import dataclass
from typing import Sequence

import pypdfium2 as pdfium

from ..deadline import out_of_time
from ..models import PageResult, PageType
from .availability import AVAILABLE, Availability
from ..page_features import is_numeric_row
from ..pdfium_utils import PDFIUM_LOCK, clean_pdfium_text

logger = logging.getLogger(__name__)

_MAX_HEADER_LINES = 3
_MAX_HEADER_CHARS = 70  # a longer line above a table is prose, not a header
_CAPTION = re.compile(r"(Table|Figure|Fig\.) \d+")


@dataclass(frozen=True)
class Word:
    text: str
    left: float
    right: float


@dataclass(frozen=True)
class Line:
    text: str
    left: float
    bottom: float
    right: float
    top: float
    words: tuple[Word, ...]

    @property
    def height(self) -> float:
        return self.top - self.bottom

    def shares_column_with(self, other: "Line") -> bool:
        """The two lines overlap horizontally by at least 30% of the narrower one."""
        overlap = min(self.right, other.right) - max(self.left, other.left)
        return overlap > 0.3 * min(self.right - self.left, other.right - other.left)


@dataclass(frozen=True)
class Table:
    first: int  # index of the first line (a header line, if any)
    last: int
    numeric: frozenset[int]  # indexes of its numeric rows


class TableBackend:
    name = "table"
    cost = 1  # milliseconds per page, like the text backend, plus some layout work
    handles = frozenset[PageType]({PageType.TABLE})
    max_workers = 1  # PDFium-bound: with threads, splitting made a 512-page book 25% slower; raise with a process pool
    page_limit = None
    timeout = 5.0  # seconds a page before giving up on it (milliseconds a page normally)

    def is_available(self) -> Availability:
        return AVAILABLE  # needs only pypdfium2, a core dependency

    def parse(self, pdf: bytes, pages: Sequence[int]) -> list[PageResult]:
        results = []
        with PDFIUM_LOCK:
            document = pdfium.PdfDocument(pdf)
            try:
                for index in pages:
                    content = "" if out_of_time() else self._read_page(document, index)  # over budget: move on
                    results.append(PageResult(index=index, content=content, backend=self.name))
            finally:
                document.close()
        return results

    def _read_page(self, document: pdfium.PdfDocument, index: int) -> str:
        page = document[index]
        textpage = page.get_textpage()
        try:
            try:
                lines = read_lines(textpage, textpage.get_text_range())
                tables = find_tables(lines)
                if tables:
                    return clean_pdfium_text(render_page(lines, tables))
            except Exception as e:  # a layout we did not expect: keep the plain text
                logger.warning(f"Could not lay out the tables on page {index + 1}, using plain text: {e}")
            # No table found: the same text as the text backend gives.
            return clean_pdfium_text(textpage.get_text_bounded())
        finally:
            textpage.close()
            page.close()


def read_lines(textpage: pdfium.PdfTextPage, text: str) -> list[Line]:
    """Split the page text into lines, with the position of each line and word (in PDF points)."""
    lines = []
    for match in re.finditer(r"[^\r\n]+", text):
        words, current = [], None  # current: [text, left, bottom, right, top]
        for i in range(match.start(), match.end()):
            left, bottom, right, top = textpage.get_charbox(i)
            if text[i].isspace():
                if current:
                    words.append(current)
                current = None
            elif right > left:  # skip characters with no size (generated, invisible)
                if current is None:
                    current = [text[i], left, bottom, right, top]
                else:
                    current[0] += text[i]
                    current[2] = min(current[2], bottom)
                    current[3] = max(current[3], right)
                    current[4] = max(current[4], top)
        if current:
            words.append(current)
        if not words:
            lines.append(Line(match.group(), 0, 0, 0, 0, ()))
            continue
        lines.append(Line(
            text=match.group(),
            left=min(w[1] for w in words),
            bottom=min(w[2] for w in words),
            right=max(w[3] for w in words),
            top=max(w[4] for w in words),
            words=tuple(Word(w[0], w[1], w[3]) for w in words),
        ))
    return lines


def find_tables(lines: list[Line]) -> list[Table]:
    """Group nearby numeric rows in the same page column into tables, and add their header lines."""
    groups: list[list[int]] = []
    for i, line in enumerate(lines):
        if not line.words or not is_numeric_row(line.text):
            continue
        if groups and _continues(lines[groups[-1][-1]], groups[-1][-1], line, i):
            groups[-1].append(i)
        else:
            groups.append([i])

    tables = []
    for rows in groups:
        if len(rows) < 2:
            continue
        row_height = max(lines[i].height for i in rows)
        extent = _extent([lines[i] for i in rows])
        first = rows[0]
        while (
            first > 0
            and rows[0] - first < _MAX_HEADER_LINES
            and _is_header(lines[first - 1], lines[first], extent, row_height)
        ):
            first -= 1
        tables.append(Table(first=first, last=rows[-1], numeric=frozenset(rows)))
    return tables


def _continues(previous: Line, previous_index: int, line: Line, index: int) -> bool:
    """`line` is the next row of the table that `previous` belongs to: just below it, in the same column."""
    return (
        index - previous_index <= 3
        and line.top < previous.top
        and previous.bottom - line.top < 3.5 * previous.height
        and line.shares_column_with(previous)
    )


def _extent(lines: list[Line]) -> Line:
    """A line covering the area of the given lines (used for its position only)."""
    return Line("", min(l.left for l in lines), min(l.bottom for l in lines),
                max(l.right for l in lines), max(l.top for l in lines), ())


def _is_header(line: Line, below: Line, table: Line, row_height: float) -> bool:
    """`line`, just above `below`, is a header of the table whose numeric rows cover `table`."""
    return (
        bool(line.words)
        and not _CAPTION.match(line.text)
        and len(line.text) <= _MAX_HEADER_CHARS
        and line.height <= 2.5 * row_height  # taller means PDFium merged lines from two page columns
        and line.top >= below.top
        and line.bottom - below.top <= 3 * row_height
        and line.shares_column_with(table)
    )


def to_rows(lines: list[Line], table: Table) -> list[list[str]]:
    """The table's cells: columns from the gaps between words in its numeric rows."""
    gap = 0.6 * max(lines[i].height for i in table.numeric)  # wider than a space, narrower than a column gap
    columns = _column_spans([w for i in table.numeric for w in lines[i].words], gap)
    boundaries = [(columns[k][1] + columns[k + 1][0]) / 2 for k in range(len(columns) - 1)]

    rows = []
    for i in range(table.first, table.last + 1):
        words = lines[i].words
        if i not in table.numeric and _is_phrase(words, gap):
            rows.append([" ".join(w.text for w in words)] + [""] * len(boundaries))
            continue
        cells: list[list[str]] = [[] for _ in columns]
        for word in words:
            centre = (word.left + word.right) / 2
            cells[sum(1 for b in boundaries if centre > b)].append(word.text)
        rows.append([" ".join(cell) for cell in cells])
    return rows


def _column_spans(words: list[Word], gap: float) -> list[list[float]]:
    spans: list[list[float]] = []
    for word in sorted(words, key=lambda w: w.left):
        if spans and word.left - spans[-1][1] < gap:
            spans[-1][1] = max(spans[-1][1], word.right)
        else:
            spans.append([word.left, word.right])
    return spans


def _is_phrase(words: Sequence[Word], gap: float) -> bool:
    return all(b.left - a.right < gap for a, b in zip(words, words[1:]))


def to_markdown(rows: list[list[str]]) -> str:
    keep = [k for k in range(len(rows[0])) if any(row[k] for row in rows)]
    rows = [[row[k].replace("|", "\\|") for k in keep] for row in rows]
    lines = ["| " + " | ".join(rows[0]) + " |", "|" + " --- |" * len(keep)]
    lines += ["| " + " | ".join(row) + " |" for row in rows[1:]]
    return "\n".join(lines)


def render_page(lines: list[Line], tables: list[Table]) -> str:
    """The page text, with each table's lines replaced by a Markdown table."""
    starts = {t.first: t for t in tables}
    out, i = [], 0
    while i < len(lines):
        table = starts.get(i)
        if table is None:
            out.append(lines[i].text)
            i += 1
        else:
            out.append("\n" + to_markdown(to_rows(lines, table)) + "\n")
            i = table.last + 1
    return "\n".join(out)
