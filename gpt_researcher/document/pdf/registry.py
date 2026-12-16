"""Holds the backends, picks the cheapest one for a page type, and the next one to try if it fails."""

import logging
from typing import Iterable

from .backends import PageBackend
from .models import PageType

logger = logging.getLogger(__name__)


class BackendRegistry:
    """Backends ordered by cost. Each backend says whether it can run here (is_available:
    dependencies installed, models downloaded, API key set); the ones that cannot are
    dropped once, here, so the check runs once per process: installing a dependency or
    setting a key needs a restart.
    """

    def __init__(self, backends: Iterable[PageBackend]):
        self._backends = sorted((b for b in backends if _check(b)), key=lambda b: b.cost)
        logger.info(f"PDF backends in use: {', '.join(self.in_use)}")

    @property
    def in_use(self) -> list[str]:
        """Names of the backends that can run here, cheapest first."""
        return [b.name for b in self._backends]

    def select(self, page_type: PageType) -> PageBackend:
        """The cheapest available backend that handles this page type (the first rung of its ladder)."""
        return self.ladder(page_type)[0]

    def ladder(self, page_type: PageType) -> list[PageBackend]:
        """The backends to try for a page of this type, in order, until one reads it:

        1. the specialists: backends that handle this type (and not every type), cheapest first;
        2. the text backend, if not already there: read whatever text layer the page has;
        3. the generalists: backends that handle every page type (the vision backend),
           cheapest first. They can read anything but cost the most, so they come last.
        """
        every_type = frozenset(PageType)
        specialists = [b for b in self._backends if page_type in b.handles and b.handles != every_type]
        generalists = [b for b in self._backends if b.handles == every_type]
        text = next((b for b in self._backends if PageType.TEXT in b.handles and b.handles != every_type), None)
        if text is None:
            raise LookupError("No available PDF backend handles text pages")
        return specialists + ([text] if text not in specialists else []) + generalists

    def get(self, name: str) -> PageBackend:
        for backend in self._backends:
            if backend.name == name:
                return backend
        raise KeyError(f"No PDF backend named '{name}'")


def _check(backend: PageBackend) -> bool:
    """Ask the backend whether it can run here; log why not (logged once per process)."""
    try:
        status = backend.is_available()
    except Exception as e:  # a broken check must not break PDF parsing: treat it as unavailable
        logger.warning(f"PDF backend '{backend.name}' could not check its availability, not used: {e}")
        return False
    if not status:
        reason = getattr(status, "reason", "") or "not available here"
        logger.info(f"PDF backend '{backend.name}' not used: {reason}")
    return bool(status)
