"""The table backend on its own (not registered in the engine yet).

Generated pages always run. The real-paper checks run when the fixtures are
present (python tests/pdf/fetch_fixtures.py), and are skipped otherwise.
"""

import re

import pytest

from gpt_researcher.document.pdf import TableBackend, TextBackend
from gpt_researcher.document.pdf.backends import table as table_module
from gpt_researcher.document.pdf.backends.table import to_markdown

from .cases import FIXTURES_DIR
from .synthetic_pdf import PROSE, build_pdf

# Courier keeps the columns aligned; the wide gaps between them are what marks a column.
TABLE_LINES = [
    ("Helvetica", PROSE, 10),
    ("Courier", "Model        MNLI     QQP      SST-2", 10),
    ("Courier", "BERT         84.6     71.2     93.5", 10),
    ("Courier", "RoBERTa      90.2     92.2     96.4", 10),
    ("Courier", "XLNet        89.8     91.8     95.6", 10),
    ("Helvetica", "Table 1: Results on three tasks.", 10),
]


def read(pdf: bytes, backend=None, page: int = 0) -> str:
    return (backend or TableBackend()).parse(pdf, [page])[0].content


def markdown_tables(text: str) -> list[str]:
    return re.findall(r"(?:^\|.*\n?)+", text, re.M)


def words(text: str) -> list[str]:
    """The words of a page, ignoring Markdown table syntax and spacing."""
    return sorted(w for w in text.replace("|", " ").split() if w != "---")


def numbers(text: str) -> list[str]:
    """The words with a digit in them: what a table must never lose.

    (Line-break hyphens are ignored: a cell drops PDFium's end-of-line hyphen marker.)"""
    return sorted(w.rstrip("-") for w in words(text) if any(c.isdigit() for c in w))


def test_generated_table_becomes_markdown():
    text = read(build_pdf(TABLE_LINES))
    [table] = markdown_tables(text)
    assert table.splitlines()[0] == "| Model | MNLI | QQP | SST-2 |"
    assert "| RoBERTa | 90.2 | 92.2 | 96.4 |" in table
    assert "Table 1: Results on three tasks." in text  # the caption stays as text, outside the table


def test_no_word_is_lost_or_added():
    pdf = build_pdf(TABLE_LINES)
    assert words(read(pdf)) == words(read(pdf, TextBackend()))


def test_page_without_a_table_reads_as_the_text_backend_does():
    pdf = build_pdf([("Helvetica", PROSE, 10)] * 20)
    assert read(pdf) == read(pdf, TextBackend())


def test_falls_back_to_plain_text_when_layout_fails(monkeypatch):
    def broken(lines):
        raise ValueError("unexpected layout")

    monkeypatch.setattr(table_module, "find_tables", broken)
    pdf = build_pdf(TABLE_LINES)
    assert read(pdf) == read(pdf, TextBackend())


def test_markdown_drops_empty_columns_and_escapes_pipes():
    assert to_markdown([["a", "", "b|c"], ["1", "", "2"]]) == "| a | b\\|c |\n| --- | --- |\n| 1 | 2 |"


def test_backend_metadata():
    backend = TableBackend()
    assert backend.name == "table" and backend.is_available()
    assert backend.cost > TextBackend.cost


# Real papers: rows we expect to come out as cells. (fixture, page index, row)
PAPER_ROWS = [
    ("two-column-paper.pdf", 5, "| BERTLARGE | 86.7/85.9 | 72.1 | 92.7 | 94.9 | 60.5 | 86.5 | 89.3 | 70.1 | 82.1 |"),
    ("two-column-paper.pdf", 8, "| 12 | 1024 | 16 | 3.54 | 85.7 | 86.9 | 93.3 |"),
    ("borderless-table.pdf", 6, "| + pretrain even longer | 160GB | 8K | 500K | 94.6/89.4 | 90.2 | 96.4 |"),
    ("borderless-table.pdf", 8, "| BERTLARGE | 84.1 | 90.9 | 79.0 | 81.8 |"),  # left column of a two-column page
    ("borderless-table.pdf", 8, "| XLNetLARGE | 81.7 | 85.4 | 80.2 |"),  # right column, same page
    ("borderless-table.pdf", 12, "| Learning Rate | 1e-5 | 1.5e-5 | {1e-5, 2e-5, 3e-5} |"),
]

TABLE_PAGES = [("two-column-paper.pdf", p) for p in (5, 6, 7, 8, 15)] + [
    ("borderless-table.pdf", p) for p in (3, 4, 5, 6, 7, 8, 12)
]


def fixture_bytes(name: str) -> bytes:
    path = FIXTURES_DIR / name
    if not path.exists():
        pytest.skip(f"{name} not found: run python tests/pdf/fetch_fixtures.py")
    return path.read_bytes()


@pytest.mark.parametrize("name, page, row", PAPER_ROWS, ids=lambda v: str(v)[:24])
def test_paper_rows_come_out_as_cells(name, page, row):
    assert row in read(fixture_bytes(name), page=page)


@pytest.mark.parametrize("name, page", TABLE_PAGES)
def test_paper_table_pages(name, page):
    pdf = fixture_bytes(name)
    text = read(pdf, page=page)
    assert markdown_tables(text), "no table found on a page the classifier calls a table"
    assert numbers(text) == numbers(read(pdf, TextBackend(), page=page))
