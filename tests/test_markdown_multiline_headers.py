"""Regressions for extract_headers() matching extract_sections() on HTML headings."""

import importlib.util
from pathlib import Path

SOURCE = (
    Path(__file__).resolve().parents[1]
    / "gpt_researcher"
    / "actions"
    / "markdown_processing.py"
)


def _load_markdown_processing():
    spec = importlib.util.spec_from_file_location("_markdown_processing_multiline_test", SOURCE)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_multiline_html_heading_matches_extract_sections():
    mod = _load_markdown_processing()
    report = (
        "<h1>Quarterly Revenue\nand Cost Analysis</h1>\n\n"
        "Overview text.\n\n"
        "<h2>Regional Breakdown\nby Quarter</h2>\n\n"
        "Regional details.\n"
    )

    headers = mod.extract_headers(report)
    sections = mod.extract_sections(report)

    assert headers == [
        {
            "level": 1,
            "text": "Quarterly Revenue\nand Cost Analysis",
            "children": [
                {"level": 2, "text": "Regional Breakdown\nby Quarter"},
            ],
        }
    ]
    assert [s["section_title"] for s in sections] == [
        "Quarterly Revenue\nand Cost Analysis",
        "Regional Breakdown\nby Quarter",
    ]
    assert mod.table_of_contents(report) == (
        "## Table of Contents\n\n"
        "- Quarterly Revenue and Cost Analysis\n"
        "    - Regional Breakdown by Quarter\n"
    )


def test_multiline_opening_tag_heading_matches_extract_sections():
    mod = _load_markdown_processing()
    report = '<h2\n  id="summary">Executive\nSummary</h2>\n\nBody text.\n'

    assert mod.extract_headers(report) == [{"level": 2, "text": "Executive\nSummary"}]
    assert mod.extract_sections(report) == [
        {"section_title": "Executive\nSummary", "written_content": "Body text."}
    ]
    assert mod.table_of_contents(report) == "## Table of Contents\n\n- Executive Summary\n"


def test_multiple_headings_inside_wrapper_element():
    mod = _load_markdown_processing()
    report = "<div><h1>Overview</h1><h2>Details</h2><p>Body.</p></div>\n"

    assert mod.extract_headers(report) == [
        {
            "level": 1,
            "text": "Overview",
            "children": [{"level": 2, "text": "Details"}],
        }
    ]


def test_invalid_heading_levels_are_ignored():
    mod = _load_markdown_processing()
    report = "<h0>Zero</h0>\n<h7>Seven</h7>\n<h2>Valid</h2>\n"

    assert mod.extract_headers(report) == [{"level": 2, "text": "Valid"}]


def test_headings_in_html_comments_are_ignored():
    mod = _load_markdown_processing()
    report = (
        "# Overview\n\n"
        "<!-- <h2>Draft</h2> -->\n\n"
        "<!--\n<h2>Old\ndraft</h2>\n-->\n\n"
        "Text <!-- <h3>Note</h3> --> goes on.\n\n"
        "## Use of `<!--` and `-->`\n"
    )

    assert mod.extract_headers(report) == [
        {
            "level": 1,
            "text": "Overview",
            "children": [{"level": 2, "text": "Use of <!-- and -->"}],
        }
    ]


def test_headings_in_script_and_style_are_ignored():
    mod = _load_markdown_processing()
    report = (
        '<script>const s = "<h2>Draft</h2>";</script>\n\n'
        '<style type="text/css">\n.note::before { content: "<h3>Note</h3>"; }\n</style>\n\n'
        "## Visible\n"
    )

    assert mod.extract_headers(report) == [{"level": 2, "text": "Visible"}]


def test_html_end_tags_keep_headings_separate():
    mod = _load_markdown_processing()
    for end_tag in ("</H2>", "</h2 >"):
        report = f"<h2>Costs{end_tag}\n\n<h2>Revenue</h2>"
        assert mod.extract_headers(report) == [
            {"level": 2, "text": "Costs"},
            {"level": 2, "text": "Revenue"},
        ]
