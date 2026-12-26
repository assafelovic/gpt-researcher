"""Headings in the TOC must be the same readable text as section titles."""

from html import escape

import markdown
import pytest
from bs4 import BeautifulSoup

from gpt_researcher.actions.markdown_processing import (
    extract_headers,
    extract_sections,
    table_of_contents,
)


@pytest.mark.parametrize(
    ("source", "title"),
    [
        ("## Results\n\nBody.", "Results"),
        ("## **Results**\n\nBody.", "Results"),
        ("## *Discussion*\n\nBody.", "Discussion"),
        ("## Research &amp; Development\n\nBody.", "Research & Development"),
        ("## [API guide](https://example.com/api)\n\nBody.", "API guide"),
        ("## `status_code`\n\nBody.", "status_code"),
        ("## A &#8804; B &amp; C.\n\nBody.", "A ≤ B & C."),
    ],
)
def test_header_text_matches_section_title(source, title):
    headers = extract_headers(source)
    sections = extract_sections(source)
    assert headers[0]["text"] == title
    assert sections[0]["section_title"] == title
    assert f"- {escape(title, quote=False)}\n" in table_of_contents(source)
    assert "<" not in table_of_contents(source)


def test_nested_formatted_headers_keep_plain_text():
    source = "# **Report**\n\n## [Findings](https://example.com)\n\nActual findings."
    assert extract_headers(source) == [
        {
            "level": 1,
            "text": "Report",
            "children": [{"level": 2, "text": "Findings"}],
        }
    ]
    assert table_of_contents(source) == (
        "## Table of Contents\n\n- Report\n    - Findings\n"
    )


def test_toc_escapes_angle_brackets_from_code_spans():
    source = "## The `<div>` element\n\nBody."
    assert extract_headers(source)[0]["text"] == "The <div> element"
    assert "- The &lt;div&gt; element\n" in table_of_contents(source)


def test_section_boundary_at_heading_with_attributes():
    source = '## One\n\nFirst.\n\n<h2 id="two">Two</h2>\n\nSecond.'

    assert [h["text"] for h in extract_headers(source)] == ["One", "Two"]
    assert extract_sections(source) == [
        {"section_title": "One", "written_content": "First."},
        {"section_title": "Two", "written_content": "Second."},
    ]


@pytest.mark.parametrize(
    "title",
    ["Calling __init__", "[draft](notes)", "1. Results", "# Outline", r"Use \*stars\*"],
)
def test_toc_renders_literal_heading_text(title):
    toc = table_of_contents(f"## `{title}`")
    item = BeautifulSoup(markdown.markdown(toc), "html.parser").li
    assert item.get_text() == title
    assert item.find() is None


@pytest.mark.parametrize("entity", ["&#10;", "&#13;"])
def test_toc_keeps_a_line_break_in_one_list_item(entity):
    toc = table_of_contents(f"## Latest{entity}- Appendix")
    items = BeautifulSoup(markdown.markdown(toc), "html.parser").find_all("li")
    assert [item.get_text() for item in items] == ["Latest - Appendix"]


def test_toc_stays_readable_as_markdown_source():
    toc = table_of_contents("## 1. Introduction\n\n## Costs in snake_case (2026)")
    assert "- 1\\. Introduction\n" in toc
    assert "- Costs in snake_case (2026)\n" in toc


def test_toc_keeps_literal_dots_in_renderers_with_smart_punctuation():
    toc = table_of_contents("## Use `...`")
    # The web client's Showdown renderer substitutes an ellipsis for three raw dots.
    assert "..." not in toc
    assert BeautifulSoup(markdown.markdown(toc), "html.parser").li.get_text() == "Use ..."
