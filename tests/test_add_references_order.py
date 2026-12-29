"""Regression tests for add_references deterministic ordering.

``visited_urls`` is a set, so iterating it directly makes the report's
References section order vary run-to-run. add_references must emit the URLs
in a stable (sorted) order.
"""

from xml.etree import ElementTree

import markdown
import mistune
import pytest

from gpt_researcher.actions.markdown_processing import add_references
from gpt_researcher.utils.report_export import markdown_to_html


def test_add_references_renders_in_sorted_order():
    urls = {"https://c.example", "https://a.example", "https://b.example"}
    out = add_references("# Report", urls)

    expected_tail = (
        "\n\n\n## References\n\n"
        "- [https://a.example](https://a.example)\n"
        "- [https://b.example](https://b.example)\n"
        "- [https://c.example](https://c.example)\n"
    )
    assert out == "# Report" + expected_tail


def test_add_references_stable_across_equivalent_sets():
    # Two sets built in different insertion orders are equal but may iterate
    # differently; the rendered references must be identical.
    urls1 = set()
    for u in ("https://z.example", "https://m.example", "https://a.example"):
        urls1.add(u)
    urls2 = set()
    for u in ("https://a.example", "https://z.example", "https://m.example"):
        urls2.add(u)

    assert add_references("# R", urls1) == add_references("# R", urls2)


@pytest.mark.parametrize(
    "render", [markdown.markdown, mistune.html], ids=["markdown", "mistune"]
)
@pytest.mark.parametrize(
    ("url", "angle_brackets"),
    [
        ("https://example.org/reports/scan-12)", True),
        ("https://example.org/reports/(scan-12", True),
        ("https://example.org/reports/scan)(12", True),
        ("https://example.org/reports/scan(12)", False),
        ("https://example.org/reports/scan((12))", False),
    ],
)
def test_add_references_preserves_parentheses_in_links(render, url, angle_brackets):
    report = add_references("# Report", {url})
    destination = f"<{url}>" if angle_brackets else url
    assert report.endswith(f"- [{url}]({destination})\n")
    document = ElementTree.fromstring(f"<article>{render(report)}</article>")
    link = document.find(".//a")

    assert link is not None
    assert link.get("href") == url
    assert link.text == url
    assert not link.tail


@pytest.mark.parametrize(
    "render",
    [markdown.markdown, mistune.html, markdown_to_html],
    ids=["markdown", "mistune", "report-export"],
)
@pytest.mark.parametrize(
    "url",
    [
        "https://example.org/search?q=*research*",
        "https://example.org/_report_/results",
    ],
)
def test_add_references_displays_literal_url(render, url):
    report = add_references("# Report", {url})
    document = ElementTree.fromstring(f"<article>{render(report)}</article>")
    link = document.find(".//a")

    assert link is not None
    assert link.get("href") == url
    assert "".join(link.itertext()) == url
    assert len(link) == 0
