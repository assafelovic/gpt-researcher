"""Opt-in table layout for PDFs (PDF_TABLES)."""

import time

import pytest

from gpt_researcher.document import pdf_loader, pdf_tables
from gpt_researcher.document.pdf_loader import PDFLoader
from gpt_researcher.utils.research_cache import ResearchCache

# PDFium joins a lone digit to the number before it here, so use two digits :-)
BLANK_CELLS = [
    ["Year", "Oil", "Gas", "Coal", "Wind"],
    ["2020", "31", "24", "27", "16"],
    ["2021", "33", "", "28", "17"],
    ["2022", "", "25", "29", "19"],
]
PROSE = [
    "The committee reviewed 12 of the 40 proposals in 2019",
    "and agreed to continue the work in the next year.",
    "1. 2019, 14(3), 221, 230.",
    "2. 2020, 15(4), 118, 127.",
    "Call 555 010 2000",
    "Fax 555 010 2001",
]


def _pdf(items, size=(600, 800)):
    """A one-page PDF with ``(x, y, text)`` items in 10pt Helvetica."""
    stream = "BT /F 10 Tf\n" + "\n".join(
        "1 0 0 1 {} {} Tm ({}) Tj".format(
            x, y, text.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")
        )
        for x, y, text in items
    ) + "\nET"
    objects = [
        "<</Type/Catalog/Pages 2 0 R>>",
        "<</Type/Pages/Count 1/Kids[4 0 R]>>",
        "<</Type/Font/Subtype/Type1/BaseFont/Helvetica>>",
        f"<</Type/Page/Parent 2 0 R/MediaBox[0 0 {size[0]} {size[1]}]"
        "/Resources<</Font<</F 3 0 R>>>>/Contents 5 0 R>>",
        f"<</Length {len(stream)}>>stream\n{stream}\nendstream",
    ]
    out, offsets = "%PDF-1.4\n", []
    for number, body in enumerate(objects, 1):
        offsets.append(len(out))
        out += f"{number} 0 obj\n{body}\nendobj\n"
    xref = len(out)
    out += "xref\n0 6\n0000000000 65535 f \n"
    out += "".join(f"{offset:010d} 00000 n \n" for offset in offsets)
    out += f"trailer<</Size 6/Root 1 0 R>>\nstartxref\n{xref}\n%%EOF"
    return out.encode("latin-1")


def _table(rows, top=700, pitch=14, column=100):
    return [
        (50 + column * k, top - pitch * i, cell)
        for i, row in enumerate(rows)
        for k, cell in enumerate(row)
        if cell
    ]


@pytest.fixture
def read(tmp_path, monkeypatch):
    def _read(items, enabled=True, **kwargs):
        monkeypatch.setenv("PDF_TABLES", "true" if enabled else "")
        path = tmp_path / "file.pdf"
        path.write_bytes(_pdf(items, **kwargs))
        return PDFLoader(str(path)).load()[0].page_content

    return _read


def _cells(text):
    rows = [line for line in text.splitlines() if line.startswith("|")]
    return [[c.strip() for c in row[1:-1].split("|")] for row in rows if "---" not in row]


def test_off_by_default(tmp_path, monkeypatch):
    monkeypatch.delenv("PDF_TABLES", raising=False)
    monkeypatch.setattr(
        pdf_loader, "TableLayout", lambda: pytest.fail("table layout ran while disabled")
    )
    path = tmp_path / "file.pdf"
    path.write_bytes(_pdf(_table(BLANK_CELLS)))

    text = PDFLoader(str(path)).load()[0].page_content

    assert "|" not in text
    assert "2022 25 29 19" in text


def test_values_stay_in_their_column_when_cells_are_blank(read):
    assert _cells(read(_table(BLANK_CELLS))) == BLANK_CELLS


def test_rows_with_one_value_stay_in_the_table(read):
    rows = BLANK_CELLS + [["Mean", "", "", "", "11"]]
    assert _cells(read(_table(rows))) == rows


def test_headers_wider_than_their_column_stay_whole(read):
    rows = [
        ["Region", "Net revenue", "Gross margin"],
        ["North Zone", "12", "61%"],
        ["South Zone", "18", "22%"],
    ]
    assert _cells(read(_table(rows, column=110))) == rows


def test_table_without_a_full_header_keeps_plain_text(read):
    rows = [["Year", "Oil"]] + BLANK_CELLS[1:]
    assert read(_table(rows)) == read(_table(rows), enabled=False)


def test_data_row_is_not_used_as_the_header(read):
    rows = [
        ["Encoding", "First", "Every", "Shared"],
        ["Absent", "0.61", "N/A", "N/A"],
        ["One axis", "0.64", "0.63", "0.62"],
        ["Two axes", "0.65", "0.66", "0.67"],
    ]
    assert read(_table(rows)) == read(_table(rows), enabled=False)


def test_year_values_are_not_used_as_the_header(read):
    rows = [
        ["Project", "Start year", "End year"],
        ["Alpha", "2018", "2020"],
        ["Beta", "2019", "2021"],
        ["Gamma", "2022", ""],
    ]
    assert _cells(read(_table(rows))) == rows


def test_grouped_year_headers_keep_empty_cells(read):
    rows = [
        ["Group", "Actual", "Actual", "Forecast"],
        ["Office", "2021", "2022", "2023"],
        ["North", "", "15", "23"],
        ["South", "17", "19", ""],
    ]
    assert _cells(read(_table(rows))) == rows[1:]


@pytest.mark.parametrize("page", ["11", "Page 11"])
def test_page_number_stays_above_year_columns(read, page):
    rows = [
        ["Region", "2020", "2023"],
        ["North", "1987", "2021"],
        ["South", "", "2012"],
    ]
    text = read(_table([["Annual report", "Sales", page]] + rows))
    assert _cells(text) == rows
    assert page in text.split("|", 1)[0]


@pytest.mark.parametrize(
    "values",
    [
        [["North", "1987", "2021"], ["South", "", "342"]],
        [["North", "N/A", "2021"]],
        [["North", "345", "N/A"], ["South Zone", "2010", "2020"]],
    ],
)
def test_year_columns_with_other_values_under_a_group_label(read, values):
    rows = [["Region", "2020", "2023"], *values]
    assert _cells(read(_table([["Group", "Actual", "Forecast"]] + rows))) == rows


def test_consecutive_year_columns_under_a_group_label(read):
    rows = [["Region", "2022", "2023"], ["North", "1987", "2021"]]
    assert _cells(read(_table([["Group", "Actual", "Forecast"]] + rows))) == rows


def test_year_header_below_a_title(read):
    rows = [
        ["Region", "2022", "2023"],
        ["North", "31", "24"],
        ["South", "33", "26"],
    ]
    items = [(50, 714, "Annual totals")] + _table(rows)
    assert _cells(read(items)) == rows


def test_header_can_name_a_year(read):
    rows = [
        ["Region", "2023", "Change", "Share"],
        ["North", "31", "24", "27"],
        ["South", "33", "26", "28"],
    ]
    assert _cells(read(_table(rows))) == rows


def test_text_around_a_table_is_kept(read):
    items = [(50, 740, PROSE[0])] + _table(BLANK_CELLS) + [(50, 600, PROSE[1])]
    text = read(items)
    assert _cells(text) == BLANK_CELLS
    assert text.index(PROSE[0]) < text.index("| Year") < text.index(PROSE[1])


def test_page_without_a_table_is_unchanged(read):
    items = [(50, 700 - 14 * i, line) for i, line in enumerate(PROSE)]
    assert read(items) == read(items, enabled=False)


def test_plain_text_is_kept_when_words_would_change(read, monkeypatch):
    plain = read(_table(BLANK_CELLS), enabled=False)
    monkeypatch.setattr(pdf_tables, "_to_markdown", lambda *a: "| invented |")
    assert read(_table(BLANK_CELLS)) == plain


def test_layout_error_keeps_plain_text(read, monkeypatch):
    plain = read(_table(BLANK_CELLS), enabled=False)

    def fail(*args):
        raise RuntimeError("broken page")

    monkeypatch.setattr(pdf_tables, "_read_lines", fail)
    assert read(_table(BLANK_CELLS)) == plain


def test_staircase_page_does_not_multiply_the_output(read):
    # Every row starts further right, so a naive layout adds columns per row :-)
    items = [
        (10 + 12 * r + 9000 * k, 19000 - 12 * r, "1") for r in range(700) for k in range(3)
    ]
    size = (30000, 20000)
    plain = read(items, enabled=False, size=size)
    started = time.monotonic()
    text = read(items, size=size)
    assert time.monotonic() - started < 5
    assert len(text) <= 2 * len(plain)


@pytest.mark.parametrize(
    "limit, value", [("MAX_PAGE_CHARS", 10), ("MAX_TABLE_CELLS", 5), ("MAX_DOCUMENT_SECONDS", -1)]
)
def test_limits_fall_back_to_plain_text(read, monkeypatch, limit, value):
    plain = read(_table(BLANK_CELLS), enabled=False)
    monkeypatch.setattr(pdf_tables, limit, value)
    assert read(_table(BLANK_CELLS)) == plain


def test_cached_page_is_not_reused_after_the_setting_changes(tmp_path, monkeypatch):
    cache = ResearchCache(tmp_path)
    url = "https://example.com/report.pdf"
    monkeypatch.delenv("PDF_TABLES", raising=False)
    assert cache.set_scraped_page("bs", {"url": url, "raw_content": "plain " * 50})
    assert cache.get_scraped_page("bs", url)
    monkeypatch.setenv("PDF_TABLES", "true")
    assert cache.get_scraped_page("bs", url) is None
