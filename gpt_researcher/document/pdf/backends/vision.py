"""Vision LLM: the last resort, for pages every other backend failed to read.

Each page is rendered to a PNG with pypdfium2 and sent to a chat model that
accepts images, which writes the page back as Markdown. The model comes from
gpt-researcher's own LLM setup (GenericLLMProvider, the same SMART_LLM and
provider settings and API keys as the research run, including azure_openai).

Off unless switched on, because it costs money per page and sends the page to
an outside service:

    PDF_VISION_BACKEND=true                # switch it on
    PDF_VISION_LLM=azure_openai:gpt-4o     # optional: a vision model, else SMART_LLM

Without the switch, or without credentials for the provider (no token), it is
unavailable: the engine drops it and keeps the other backends' results.
"""

from gpt_researcher.document.pdf.models import PageType


import base64
import io
import logging
import os
import threading
from typing import Any, Sequence

import pypdfium2 as pdfium

from ..deadline import out_of_time
from ..models import PageResult, PageType
from .availability import AVAILABLE, Availability, unavailable
from ..pdfium_utils import PDFIUM_LOCK

logger = logging.getLogger(__name__)

PROMPT = (
    "This image is one page of a PDF. Transcribe it to Markdown, in reading order. "
    "Keep every word and number. Write tables as Markdown tables and equations as LaTeX. "
    "Describe each figure or chart in one or two sentences, in square brackets. "
    "Reply with the page content only, no comments."
)


class VisionBackend:
    name = "vision"
    cost = 100  # cents and seconds per page, versus milliseconds: always the last resort
    handles = frozenset[PageType](PageType)  # it can read any page; the registry only reaches it when others fail
    max_workers = 4  # waits on the network: several pages in flight, capped for rate limits and cost
    page_limit = 20  # most pages of one document it may read: caps the cost (set per instance in __init__)
    timeout = 60.0  # seconds a page: also the model call's own timeout (set per instance in __init__)

    def __init__(self, llm: str | None = None, dpi: int = 150, timeout: float = 60, page_limit: int = 20):
        """llm: "provider:model" (default: PDF_VISION_LLM, else the SMART_LLM setting).
        timeout: seconds per page. page_limit: most pages of one document it may read, to cap
        the cost (the engine enforces it across every call for that document)."""
        self.llm = llm
        self.dpi = dpi
        self.timeout = timeout
        self.page_limit = page_limit
        self._model: Any = None
        self._model_lock = threading.Lock()

    def is_available(self) -> Availability:
        if os.getenv("PDF_VISION_BACKEND", "").strip().lower() not in ("1", "true", "yes"):
            return unavailable("switched off (set PDF_VISION_BACKEND=true to use it)")
        try:
            self._get_model()  # fails when there is no API key for the provider
            return AVAILABLE
        except Exception as e:
            return unavailable(f"switched on, but its model cannot be built (API key set?): {e}")

    def parse(self, pdf: bytes, pages: Sequence[int]) -> list[PageResult]:
        results = []
        with PDFIUM_LOCK:
            document = pdfium.PdfDocument(pdf)
        try:
            for index in pages:
                if out_of_time():  # over budget: the pages not read come back empty
                    results.append(PageResult(index=index, content="", backend=self.name))
                    continue
                with PDFIUM_LOCK:  # render under the lock; call the model outside it
                    image = _render_png(document, index, self.dpi)
                results.append(PageResult(index=index, content=self._read(image, index), backend=self.name))
        finally:
            with PDFIUM_LOCK:
                document.close()
        return results

    def _read(self, png: bytes, index: int) -> str:
        from langchain_core.messages import HumanMessage

        image_url = "data:image/png;base64," + base64.b64encode(png).decode()
        message = HumanMessage(content=[
            {"type": "text", "text": PROMPT},
            {"type": "image_url", "image_url": {"url": image_url}},
        ])
        try:
            reply = self._get_model().invoke([message])
        except Exception as e:  # timeout, rate limit, rejected token...: this page stays unread
            logger.warning(f"Vision model failed on page {index + 1}: {e}")
            return ""
        return _text_of(reply.content).strip()

    def _get_model(self):
        """The chat model, built once, through gpt-researcher's own provider setup."""
        with self._model_lock:
            if self._model is None:
                from gpt_researcher.config import Config
                from gpt_researcher.llm_provider import GenericLLMProvider

                provider, model = Config.parse_llm(self.llm or os.getenv("PDF_VISION_LLM") or Config().smart_llm)
                self._model = GenericLLMProvider.from_provider(
                    provider, model=model, timeout=self.timeout, max_retries=1, verbose=False
                ).llm
            return self._model


def _render_png(document: pdfium.PdfDocument, index: int, dpi: int) -> bytes:
    page = document[index]
    try:
        buffer = io.BytesIO()
        page.render(scale=dpi / 72).to_pil().save(buffer, format="PNG")
        return buffer.getvalue()
    finally:
        page.close()


def _text_of(content) -> str:
    """A chat reply's text: a string, or a list of content blocks."""
    if isinstance(content, str):
        return content
    return "".join(b.get("text", "") if isinstance(b, dict) else str(b) for b in content)
