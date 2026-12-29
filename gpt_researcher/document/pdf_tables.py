"""Optional layout of numeric PDF tables as Markdown.

Plain text extraction drops empty cells, so "2022 | | 25 | 29" reads
"2022 25 29" and each value appears to belong to the column before it. PDFium
knows where every character sits, which is enough to put cells back in their
columns.

PDFs are untrusted. Work is bounded per page and per document, and a page keeps
its plain text unless the laid-out version contains exactly the same words.
"""

import os
import re
import time
from dataclasses import dataclass

MAX_PAGE_CHARS = 20_000
MAX_TABLE_CELLS = 5_000
MAX_DOCUMENT_SECONDS = 10.0

_MIN_COLUMNS = 3
_MAX_COLUMNS = 50
_MAX_HEADER_LINES = 3
_GAP = 0.6  # Space between columns, as a share of the line height :-)
_MAX_HEADER_CHARS = 70
_MAX_NUMBER_CHARS = 30
_NUMBER = re.compile(r"[(\[]?[-+−]?[$€£¥]?[(]?\d[\d.,/]*[%a-zA-Z]{0,2}[)\]†*]*")
_YEAR = re.compile(r"(19|20)\d\d")
_CAPTION = re.compile(r"(Table|Figure|Fig\.) \d+")


def pdf_tables_enabled() -> bool:
    return os.getenv("PDF_TABLES", "").strip().lower() in ("1", "true", "yes", "on")


@dataclass(frozen=True)
class _Word:
    text: str
    left: float
    right: float


@dataclass(frozen=True)
class _Line:
    text: str
    left: float
    bottom: float
    right: float
    top: float
    words: tuple[_Word, ...]

    @property
    def height(self) -> float:
        return self.top - self.bottom

    def overlaps(self, other: "_Line") -> bool:
        shared = min(self.right, other.right) - max(self.left, other.left)
        return shared > 0.3 * min(self.right - self.left, other.right - other.left)

    def is_numeric(self) -> bool:
        tokens = self.text.split()
        numbers = sum(map(_is_number, tokens))
        return numbers >= 2 and numbers / len(tokens) >= 0.5

    def has_one_value(self) -> bool:
        """A table row whose other cells are empty: a label, a wide space, a number."""
        if len(self.words) < 2 or not _is_number(self.words[-1].text):
            return False
        return self.words[-1].left - self.words[-2].right >= _GAP * self.height


def _is_number(token: str) -> bool:
    return len(token) <= _MAX_NUMBER_CHARS and bool(_NUMBER.fullmatch(token))


class TableLayout:
    """Lays out the tables of one document within a shared time budget."""

    def __init__(self) -> None:
        self._deadline = time.monotonic() + MAX_DOCUMENT_SECONDS

    def apply(self, textpage, plain: str) -> str:
        """Return ``plain`` with its tables as Markdown, or ``plain`` unchanged."""
        if textpage.count_chars() > MAX_PAGE_CHARS or time.monotonic() > self._deadline:
            return plain
        text = textpage.get_text_range()
        # Characters outside the basic plane shift the positions; skip the page :-)
        if len(text) != textpage.count_chars():
            return plain
        lines = _read_lines(textpage, text)
        parts, position = [], 0
        for first, last, numeric in _find_tables(lines):
            table = _to_markdown(lines, first, last, numeric)
            if table:
                parts += [line.text for line in lines[position:first]] + ["", table, ""]
                position = last + 1
        if not parts:
            return plain
        result = "\n".join(parts + [line.text for line in lines[position:]])
        return result if _words(result) == _words(plain) else plain


def _words(text: str) -> list[str]:
    # PDFium marks a hyphenated line break; the caller has already cleaned plain :-)
    text = text.replace("\x02", "-\n").replace("\ufffe", "-\n")
    return sorted(w for w in text.replace("\\|", " ").replace("|", " ").split() if w != "---")


def _read_lines(textpage, text: str) -> list[_Line]:
    lines = []
    for match in re.finditer(r"[^\r\n]+", text):
        words, boxes, current = [], [], None
        for i in range(match.start(), match.end()):
            if text[i].isspace():
                current = None
                continue
            box = textpage.get_charbox(i)
            if box[2] <= box[0]:
                continue
            if current is None:
                current = []
                words.append(current)
            current.append((text[i], box))
            boxes.append(box)
        if not boxes:
            lines.append(_Line(match.group(), 0, 0, 0, 0, ()))
            continue
        lines.append(_Line(
            match.group(),
            min(b[0] for b in boxes), min(b[1] for b in boxes),
            max(b[2] for b in boxes), max(b[3] for b in boxes),
            tuple(
                _Word("".join(c for c, _ in w), w[0][1][0], max(b[2] for _, b in w))
                for w in words
            ),
        ))
    return lines


def _find_tables(lines: list[_Line]) -> list[tuple[int, int, list[int]]]:
    """Group nearby numeric lines, with up to three header lines above each group."""
    groups: list[list[int]] = []
    for i, line in enumerate(lines):
        if not line.words:
            continue
        starts_table = line.is_numeric()
        if not starts_table and not line.has_one_value():
            continue
        above = lines[groups[-1][-1]] if groups else None
        if (
            above is not None
            and i - groups[-1][-1] <= 3
            and line.top < above.top
            and above.bottom - line.top < 3.5 * above.height
            and line.overlaps(above)
        ):
            groups[-1].append(i)
        elif starts_table:
            groups.append([i])

    tables, used = [], -1
    for rows in groups:
        if len(rows) < 2:
            continue
        body = [lines[i] for i in rows]
        area = _Line(
            "", min(b.left for b in body), 0, max(b.right for b in body), 0, ()
        )
        height = max(b.height for b in body)
        first = rows[0]
        while (
            first - 1 > used
            and rows[0] - first < _MAX_HEADER_LINES
            and lines[first - 1].words
            and len(lines[first - 1].text) <= _MAX_HEADER_CHARS
            and not _CAPTION.match(lines[first - 1].text)
            and lines[first - 1].height <= 2.5 * height
            and 0 <= lines[first - 1].top - lines[first].top
            and lines[first - 1].bottom - lines[first].top <= 3 * height
            and lines[first - 1].overlaps(area)
        ):
            first -= 1
        tables.append((first, rows[-1], rows))
        used = rows[-1]
    return tables


def _to_markdown(lines: list[_Line], first: int, last: int, numeric: list[int]) -> str:
    gap = _GAP * max(lines[i].height for i in numeric)
    spans: list[list[float]] = []
    for word in sorted((w for i in numeric for w in lines[i].words), key=lambda w: w.left):
        if spans and word.left - spans[-1][1] < gap:
            spans[-1][1] = max(spans[-1][1], word.right)
        else:
            spans.append([word.left, word.right])
    if not _MIN_COLUMNS <= len(spans) <= _MAX_COLUMNS or len(spans) * (last - first + 1) > MAX_TABLE_CELLS:
        return ""
    # The header has to name every column, except perhaps the label column.
    # Without one the values cannot be attributed, so keep the plain text :-)
    header = numeric[0]
    if not all(_YEAR.fullmatch(w.text) for w in lines[header].words[1:]):
        header -= 1
        if header < first:
            return ""
    elif header > first and not any(c.isdigit() for c in lines[header - 1].text):
        # Start and end years can be data. Keep consecutive year headings,
        # and check every rendered row, including rows ending in N/A.
        labels = _phrases(lines[header - 1].words, gap)
        years = [int(w.text) for w in lines[header].words[1:]]
        if (
            [_best_column(p, spans) for p in labels] == list(range(len(spans)))
            and any(abs(a - b) != 1 for a, b in zip(years, years[1:]))
            and all(
                _YEAR.fullmatch(w.text)
                for i in range(header + 1, last + 1)
                for w in lines[i].words
                if _best_column(w, spans) != 0
            )
        ):
            header -= 1
    phrases = _phrases(lines[header].words, gap)
    columns = [_best_column(p, spans) for p in phrases]
    if len(set(columns)) != len(columns) or not set(range(1, len(spans))) <= set(columns):
        return ""
    # A row with a value in it is data, even when "N/A" ends it.
    if header < numeric[0] and any(
        _is_number(p.text) and not _YEAR.fullmatch(p.text) for p in phrases
    ):
        return ""

    rows = []
    for i in range(header, last + 1):
        cells: list[list[str]] = [[] for _ in spans]
        # Headers can be wider than their column, so place whole phrases :-)
        words = _phrases(lines[i].words, gap) if i == header else lines[i].words
        for word in words:
            cells[_best_column(word, spans)].append(word.text)
        rows.append([" ".join(cell).replace("|", "\\|") for cell in cells])
    above = [line.text for line in lines[first:header]]
    markdown = ["| " + " | ".join(row) + " |" for row in rows]
    markdown.insert(1, "|" + " --- |" * len(spans))
    return "\n".join(above + ([""] if above else []) + markdown)


def _phrases(words: tuple[_Word, ...], gap: float) -> list[_Word]:
    """Join words separated by ordinary spaces."""
    phrases: list[_Word] = []
    for word in words:
        if phrases and word.left - phrases[-1].right < gap:
            before = phrases[-1]
            phrases[-1] = _Word(f"{before.text} {word.text}", before.left, word.right)
        else:
            phrases.append(word)
    return phrases


def _best_column(phrase: _Word, spans: list[list[float]]) -> int:
    """The column the phrase covers most, or the closest one."""
    return max(
        range(len(spans)),
        key=lambda k: min(phrase.right, spans[k][1]) - max(phrase.left, spans[k][0]),
    )
