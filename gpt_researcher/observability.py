"""Optional, failure-isolated research lifecycle events.

The core researcher deliberately does not interpret or persist these events.
Consumers can provide either a callable or an object exposing ``on_event``.
Observer failures must never change research results.
"""

import asyncio
import inspect
import logging
from collections.abc import Callable
from typing import Any, Protocol

logger = logging.getLogger(__name__)


class ResearchObserver(Protocol):
    """Object-style observer accepted by :class:`GPTResearcher`."""

    def on_event(self, event: str, **fields: Any) -> Any: ...


async def emit_research_event(
    observer: ResearchObserver | Callable[..., Any] | None,
    event: str,
    **fields: Any,
) -> None:
    """Notify an observer without allowing telemetry to affect research."""
    if observer is None:
        return

    try:
        handler = getattr(observer, "on_event", None)
        if not callable(handler):
            # A callable observer may carry an inactive optional
            # ``on_event`` attribute (e.g. ``None``); fall back to
            # calling the observer itself instead of the attribute.
            handler = observer
        result = handler(event, **fields)
        if inspect.isawaitable(result):
            await _await_observer(result, event)
    except Exception as exc:  # noqa: BLE001 - observers must never affect research
        logger.debug("Research observer failed for %s: %s", event, type(exc).__name__)


async def _await_observer(result: Any, event: str) -> None:
    """Await an observer result, isolating its cancellation from the caller.

    Cancelling a task owned by the observer (for example, a telemetry
    exporter shutting down) must not cancel the research awaiting it, so the
    observer runs shielded and a ``CancelledError`` that was not requested
    on the current task is treated like any other observer failure. A
    cancellation requested on the current task still propagates, and the
    observer task is cancelled with it, as before.
    """
    observer_task = asyncio.ensure_future(result)
    try:
        await asyncio.shield(observer_task)
    except asyncio.CancelledError:
        current = asyncio.current_task()
        if current is not None and current.cancelling():
            observer_task.cancel()
            raise
        logger.debug("Research observer cancelled for %s", event)
