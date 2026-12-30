"""Render Markdown reports to PDF and DOCX.

Report text is untrusted: it is LLM output built from scraped pages, and raw HTML
survives Markdown conversion. The converters would otherwise resolve whatever that
HTML points at, which allows reading local files (``<link rel="attachment"
href="file:///...">``) and requests to internal hosts. Everything a report refers to
goes through :func:`load_report_image`, which only returns images, and only from the
outputs directory, ``data:`` URIs or public http(s) hosts. Report text is never
evaluated as a template.
"""

from __future__ import annotations

import logging
import mimetypes
import os
import tempfile
from io import BytesIO
from pathlib import Path
from urllib.parse import unquote, urlsplit
from urllib.request import DataHandler, Request

import mistune
import requests

from gpt_researcher.utils.url_security import (
    UnsafeURLError,
    validate_redirect_hook,
    validate_url,
)

logger = logging.getLogger(__name__)

MAX_IMAGE_BYTES = 10 * 1024 * 1024
IMAGE_TIMEOUT_SECONDS = 10

# Relative and root-relative references resolve against this reserved host, so the
# loader can tell them apart from real URLs and map them to the outputs directory. :-)
_LOCAL_HOST = "report.invalid"
_LOCAL_BASE_URL = f"https://{_LOCAL_HOST}/"

# An allowlist, because Pillow hands formats such as EPS to external programs. :-)
_IMAGE_TYPES = frozenset(
    {"image/png", "image/jpeg", "image/gif", "image/bmp", "image/webp", "image/svg+xml"}
)
_PILLOW_FORMATS = ("PNG", "JPEG", "GIF", "BMP", "WEBP")
# Formats python-docx can embed as they are. :-)
_DOCX_FORMATS = {"PNG": ".png", "JPEG": ".jpg", "GIF": ".gif", "BMP": ".bmp"}

_render_markdown = mistune.create_markdown(
    escape=False,
    plugins=["table", "strikethrough", "url", "footnotes", "task_lists"],
)


def markdown_to_html(text: str) -> str:
    """Convert report Markdown to an HTML fragment."""
    return _render_markdown(text)


def _load_local_image(path: str, outputs_dir: Path) -> tuple[bytes, str]:
    root = outputs_dir.resolve()
    relative = unquote(path).lstrip("/")
    prefix = f"{outputs_dir.name}/"
    if not relative.startswith(prefix):
        raise UnsafeURLError(f"Report image is outside the outputs directory: {path}")
    target = (root / relative[len(prefix):]).resolve()
    if not target.is_relative_to(root):
        raise UnsafeURLError(f"Report image is outside the outputs directory: {path}")
    content_type = mimetypes.guess_type(target.name)[0]
    if content_type not in _IMAGE_TYPES:
        raise UnsafeURLError(f"Report resource is not an image: {path}")
    return target.read_bytes(), content_type


def _load_data_image(url: str) -> tuple[bytes, str]:
    with DataHandler().data_open(Request(url)) as response:
        content_type = response.headers.get_content_type()
        if content_type not in _IMAGE_TYPES:
            raise UnsafeURLError("Report data URI is not an image")
        return response.read(), content_type


def _load_remote_image(url: str) -> tuple[bytes, str]:
    validate_url(url)
    with requests.get(
        url,
        stream=True,
        timeout=IMAGE_TIMEOUT_SECONDS,
        hooks={"response": validate_redirect_hook},
    ) as response:
        response.raise_for_status()
        content_type = response.headers.get("Content-Type", "").split(";")[0].strip().lower()
        if content_type not in _IMAGE_TYPES:
            raise UnsafeURLError(f"Report resource is not an image: {url}")
        body = bytearray()
        for chunk in response.iter_content(64 * 1024):
            body.extend(chunk)
            if len(body) > MAX_IMAGE_BYTES:
                raise ValueError(f"Report image exceeds {MAX_IMAGE_BYTES} bytes: {url}")
        return bytes(body), content_type


def load_report_image(url: str, outputs_dir: str | Path = "outputs") -> tuple[bytes, str]:
    """Return ``(content, content_type)`` for an image referenced by a report.

    Raises:
        ValueError: If the reference is not an image the report may use.
        OSError: If the image cannot be read or downloaded.
    """
    parts = urlsplit(url)
    scheme = parts.scheme.lower()
    if scheme == "data":
        return _load_data_image(url)
    if not scheme and not parts.netloc or parts.hostname == _LOCAL_HOST:
        return _load_local_image(parts.path, Path(outputs_dir))
    return _load_remote_image(url)


def render_pdf(
    text: str,
    file_path: str | Path,
    css_path: str | Path | None = None,
    outputs_dir: str | Path = "outputs",
) -> None:
    """Render Markdown ``text`` to a PDF at ``file_path``."""
    # Imported here because WeasyPrint loads Pango at import time, and a machine
    # without it must still be able to run research. :-)
    from weasyprint import CSS, HTML
    from weasyprint.urls import URLFetcher, URLFetcherResponse

    class ReportURLFetcher(URLFetcher):
        def fetch(self, url, headers=None):
            content, content_type = load_report_image(url, outputs_dir)
            return URLFetcherResponse(url, content, {"Content-Type": content_type})

    document = HTML(
        string=markdown_to_html(text),
        base_url=_LOCAL_BASE_URL,
        url_fetcher=ReportURLFetcher(),
    )
    stylesheets = [CSS(filename=str(css_path))] if css_path else None
    document.write_pdf(str(file_path), stylesheets=stylesheets)


def _save_docx_image(src: str, directory: str, index: int, outputs_dir: str | Path) -> str:
    from PIL import Image

    content, _ = load_report_image(src, outputs_dir)
    with Image.open(BytesIO(content), formats=_PILLOW_FORMATS) as image:
        suffix = _DOCX_FORMATS.get(image.format)
        if suffix is None:
            converted = BytesIO()
            image.convert("RGBA").save(converted, format="PNG")
            content, suffix = converted.getvalue(), ".png"
    path = os.path.join(directory, f"image-{index}{suffix}")
    Path(path).write_bytes(content)
    return path


def _add_numbered_list(document, start: str) -> int:
    """Define a numbered list in ``document`` and return its ``numId``."""
    from docx.oxml import parse_xml
    from docx.oxml.ns import nsdecls, qn

    # Word counts per abstractNum, so a nested list needs its own to leave the
    # numbers of the outer one alone. All of them must precede the w:num elements.
    numbering = document.part.numbering_part.element
    existing = numbering.findall(qn("w:abstractNum"))
    list_id = max((int(item.get(qn("w:abstractNumId"))) for item in existing), default=-1) + 1
    numbering.insert(len(existing), parse_xml(
        f'<w:abstractNum {nsdecls("w")} w:abstractNumId="{list_id}">'
        '<w:multiLevelType w:val="singleLevel"/><w:lvl w:ilvl="0">'
        f'<w:start w:val="{int(start) if start.isdecimal() else 1}"/>'
        '<w:numFmt w:val="decimal"/><w:lvlText w:val="%1."/><w:lvlJc w:val="left"/>'
        '<w:pPr><w:ind w:left="360" w:hanging="360"/></w:pPr></w:lvl></w:abstractNum>'
    ))
    return numbering.add_num(list_id).numId


def render_docx(
    text: str,
    file_path: str | Path,
    outputs_dir: str | Path = "outputs",
) -> None:
    """Render Markdown ``text`` to a DOCX at ``file_path``."""
    from bs4 import BeautifulSoup
    from docx import Document
    from htmldocx import HtmlToDocx

    soup = BeautifulSoup(markdown_to_html(text), "html.parser")
    document = Document()
    list_ids = []

    class ReportToDocx(HtmlToDocx):
        # htmldocx puts all numbered items in one Word list, so the references
        # would continue from the last number of the lists before them.
        def handle_starttag(self, tag, attrs):
            if tag == "ol":
                list_ids.append(_add_numbered_list(document, dict(attrs).get("start") or ""))
            super().handle_starttag(tag, attrs)

        def handle_endtag(self, tag):
            if tag == "ol":
                list_ids.pop()
            super().handle_endtag(tag)

        def handle_li(self):
            super().handle_li()
            if self.tags["list"][-1:] == ["ol"]:
                properties = self.paragraph._p.get_or_add_pPr().get_or_add_numPr()
                properties.get_or_add_ilvl().val = 0  # some viewers need it to show a number
                properties.get_or_add_numId().val = list_ids[-1]

    with tempfile.TemporaryDirectory() as directory:
        # htmldocx opens any path or URL in <img src>, so give it only local copies
        # of images that passed the loader. :-)
        for index, image in enumerate(soup.find_all("img")):
            try:
                image["src"] = _save_docx_image(
                    image.get("src", ""), directory, index, outputs_dir
                )
            except Exception as exc:  # noqa: BLE001 - one bad image must not lose the report
                logger.warning("Leaving an image out of the DOCX report: %s", exc)
                image.replace_with(f"[image: {image.get('alt') or 'unavailable'}]")
        ReportToDocx().add_html_to_document(str(soup), document)

    section = document.sections[0]
    max_width = section.page_width - section.left_margin - section.right_margin
    for shape in document.inline_shapes:
        if shape.width > max_width:
            shape.height = int(shape.height * max_width / shape.width)
            shape.width = max_width
    document.save(str(file_path))
