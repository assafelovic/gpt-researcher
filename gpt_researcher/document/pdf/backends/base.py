"""The interface every parsing backend implements (the Strategy in the engine)."""

from typing import Protocol, Sequence

from ..models import PageResult, PageType
from .availability import Availability


class PageBackend(Protocol):
    """Turns some pages of a PDF into text.

    To add a backend: implement this protocol and register an instance in
    gpt_researcher.document.pdf.get_engine(). Nothing else changes.
    """

    name: str  # unique, shown in logs and in each Document's metadata
    cost: int  # position on the cost ladder; the router prefers lower
    handles: frozenset[PageType]  # page types this backend can parse
    max_workers: int  # chunks of a batch it can work on at once (default 1); also a process-wide cap
    page_limit: int | None  # most pages of one document it may read (default None: no limit), e.g. to cap cost
    timeout: float  # seconds a page before the engine gives up on a chunk (timeout x its pages)

    def is_available(self) -> "Availability | bool":
        """Whether this backend can run here: packages installed, models downloaded, API key set...

        Return an Availability (see availability.py) so the registry can log why a
        backend is dropped and how to fix it; a plain bool is accepted too.
        """
        ...

    def parse(self, pdf: bytes, pages: Sequence[int]) -> list[PageResult]:
        """Parse the given 0-based pages and return one result per page, in the same order."""
        ...
