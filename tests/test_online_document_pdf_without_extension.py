"""A PDF served from a URL with no ".pdf" suffix must still be read."""

import asyncio

import pytest

from gpt_researcher.document import online_document
from gpt_researcher.document.online_document import OnlineDocumentLoader


def _minimal_pdf(text: str) -> bytes:
    stream = f"BT /F1 12 Tf 72 720 Td ({text}) Tj ET".encode()
    objects = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        (
            b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Contents 4 0 R "
            b"/Resources << /Font << /F1 5 0 R >> >> >>"
        ),
        b"<< /Length %d >>\nstream\n%s\nendstream" % (len(stream), stream),
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
    ]
    pdf = bytearray(b"%PDF-1.4\n")
    offsets = []
    for number, body in enumerate(objects, 1):
        offsets.append(len(pdf))
        pdf += b"%d 0 obj\n%s\nendobj\n" % (number, body)
    xref = len(pdf)
    pdf += b"xref\n0 %d\n0000000000 65535 f \n" % (len(objects) + 1)
    pdf += b"".join(b"%010d 00000 n \n" % offset for offset in offsets)
    pdf += b"trailer\n<< /Size %d /Root 1 0 R >>\nstartxref\n%d\n%%%%EOF\n" % (
        len(objects) + 1,
        xref,
    )
    return bytes(pdf)


@pytest.mark.parametrize(
    "url",
    [
        "https://arxiv.org/pdf/1706.03762",
        "https://example.com/bitstreams/1234/download",
    ],
)
def test_pdf_without_pdf_suffix_is_loaded(monkeypatch, url):
    class Response:
        status = 200

        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            pass

        @property
        def content(self):
            return self

        async def iter_chunked(self, size):
            yield _minimal_pdf("Research evidence")

    class Session(Response):
        def get(self, current_url, **kwargs):
            return Response()

    monkeypatch.setattr(online_document.aiohttp, "ClientSession", Session)
    monkeypatch.setattr(online_document, "validate_url", lambda value: None)

    docs = asyncio.run(OnlineDocumentLoader([url]).load())

    assert [(doc["url"], doc["raw_content"].strip()) for doc in docs] == [
        (url, "Research evidence")
    ]
