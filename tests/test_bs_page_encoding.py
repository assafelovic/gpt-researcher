"""BeautifulSoupScraper must keep pages whose charset label is narrower than their text."""

from unittest.mock import MagicMock

import pytest

from gpt_researcher.scraper.beautiful_soup.beautiful_soup import BeautifulSoupScraper


def _scrape(body: bytes, content_type: str = "text/html"):
    response = MagicMock(status_code=200, headers={"Content-Type": content_type})
    response.encoding = content_type.partition("charset=")[2] or "ISO-8859-1"
    response.iter_content.return_value = [body]
    session = MagicMock()
    session.get.return_value = response
    return BeautifulSoupScraper("https://example.com/", session).scrape()[0]


# Label, encoding the page really uses, title, text with a character the label lacks.
_PAGES = [
    ("gb2312", "gbk", "笔记本市场", "宏碁上半年出货量增长 5% – 8%。"),
    ("shift_jis", "cp932", "決算説明会", "髙橋社長は①売上高と②利益を説明した。"),
    ("euc-kr", "cp949", "자유게시판", "펲시콜라와 똠얌꿍의 가격이 올랐다."),
    ("big5", "big5hkscs", "香港新聞", "佢哋嚟咗香港。"),
]


@pytest.mark.parametrize("label, encoding, title, text", _PAGES, ids=[page[0] for page in _PAGES])
@pytest.mark.parametrize("declared_in", ["header", "meta"])
def test_text_outside_the_labelled_charset_is_kept(declared_in, label, encoding, title, text):
    meta = f'<meta charset="{label}">' if declared_in == "meta" else ""
    page = f"<html><head>{meta}<title>{title}</title></head><body><p>{text}</p><p>end</p></body></html>"
    content_type = f"text/html; charset={label}" if declared_in == "header" else "text/html"

    assert _scrape(page.encode(encoding), content_type) == f"{title}\n{text}\nend"


def test_an_invalid_byte_does_not_lose_the_page():
    page = "<meta charset='gbk'><p>第一段</p><p>?</p><p>第二段</p>".encode("gbk")

    assert _scrape(page.replace(b"?", b"\xff")) == "第一段\n\ufffd\n第二段"


@pytest.mark.parametrize(
    "body, content_type",
    [
        ("<meta charset='utf-16'><p>Größe: 5 €</p>".encode(), "text/html"),
        ("<p>Größe: 5 €</p>".encode("utf-8-sig"), "text/html; charset=ISO-8859-1"),
        ("<meta charset='utf-8'><p>Größe: 5 €</p>".encode(), "text/html; charset=no-such-charset"),
    ],
    ids=["utf-16 in meta", "BOM", "unknown label"],
)
def test_utf8_page_with_a_wrong_label(body, content_type):
    assert _scrape(body, content_type) == "Größe: 5 €"
