"""The time budget of the call a backend is running, for checks between pages.

The engine gives every chunk of pages a budget (the backend's timeout x pages) and
runs it inside `deadline(seconds)`. A backend calls `out_of_time()` between pages and
stops when it is true: the pages it has not read come back empty and move up their
ladder. A single native call (one PDFium page, one OCR page, one Docling run) cannot
be interrupted; the check runs when it returns. Outside a budget, out_of_time() is
always False, so backends run unchanged when called directly.
"""

import threading
import time
from contextlib import contextmanager

_local = threading.local()


@contextmanager
def deadline(seconds: float | None):
    """Give the calling thread `seconds` from now (None: no budget)."""
    previous = getattr(_local, "until", None)
    _local.until = None if seconds is None else time.monotonic() + seconds
    try:
        yield
    finally:
        _local.until = previous


def out_of_time() -> bool:
    until = getattr(_local, "until", None)
    return until is not None and time.monotonic() > until
