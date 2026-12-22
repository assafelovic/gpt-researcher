"""Local HTML documents must keep paragraphs, list items and table cells apart."""

import asyncio

from gpt_researcher.document.document import DocumentLoader


def _load(tmp_path, markup, name="report.html"):
    tmp_path.joinpath(name).write_text(markup, encoding="utf-8")
    return asyncio.run(DocumentLoader(str(tmp_path)).load())


def test_blocks_without_whitespace_between_them_stay_apart(tmp_path):
    docs = _load(
        tmp_path,
        "<html><head><title>Q3 results</title></head><body>"
        "<p>Revenue rose.</p><p>Costs fell.</p>"
        "<table><tr><th>2024</th><th>2025</th></tr><tr><td>120</td><td>135</td></tr></table>"
        "<ul><li>EMEA</li><li>APAC</li></ul>"
        "</body></html>",
    )

    assert [d["url"] for d in docs] == ["report.html"]
    assert docs[0]["raw_content"].split("\n") == [
        "Q3 results",
        "Revenue rose.",
        "Costs fell.",
        "2024",
        "2025",
        "120",
        "135",
        "EMEA",
        "APAC",
    ]


def test_inline_markup_does_not_split_words_or_sentences(tmp_path):
    docs = _load(
        tmp_path,
        '<p>Read the <a href="/docs">guide</a>. It is un<b>believ</b>able.</p>',
        name="report.htm",
    )

    assert docs[0]["raw_content"] == "Read the guide. It is unbelievable."


def test_header_navigation_and_footer_text_is_kept(tmp_path):
    # The user chose this file, so nothing is stripped as page furniture.
    docs = _load(
        tmp_path,
        "<header><h1>Title</h1></header><nav>Contents</nav>"
        "<script>ignored()</script><p>Body</p><footer>Source: survey</footer>",
    )

    assert docs[0]["raw_content"].split("\n") == [
        "Title",
        "Contents",
        "Body",
        "Source: survey",
    ]


def test_page_without_text_still_loads(tmp_path):
    # Uploading an image-only page must not fail as "no documents".
    docs = _load(tmp_path, '<html>\n<body>\n<img src="chart.png">\n</body>\n</html>\n')

    assert [d["url"] for d in docs] == ["report.html"]
    assert docs[0]["raw_content"].strip() == ""
