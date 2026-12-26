"""``report_completed`` must report images actually embedded, not available.

Regression test: ``write_report`` used to emit
``images_embedded=len(available_images)`` even when the returned report
embedded one or none of the pre-generated images (including the
no-usable-context path where generation is skipped entirely).
"""

import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock

from gpt_researcher import GPTResearcher

IMAGES = [
    {"url": "https://img.example/route.png", "title": "route map"},
    {"url": "https://img.example/chart.png", "title": "distance chart"},
]


class _RecordingHandler:
    def __init__(self):
        self.events = {}

    async def on_research_step(self, step, details):
        self.events[step] = details


def _run_write_report(report_text, available_images=IMAGES):
    handler = _RecordingHandler()
    researcher = GPTResearcher.__new__(GPTResearcher)
    researcher.available_images = list(available_images)
    researcher.context = "The route is 8 km long."
    researcher._current_step = "research"
    researcher.log_handler = handler
    researcher.report_generator = SimpleNamespace(
        write_report=AsyncMock(return_value=report_text)
    )
    result = asyncio.run(researcher.write_report())
    assert result == report_text
    return handler.events["report_completed"]["images_embedded"]


def test_all_available_images_embedded():
    report = (
        "The route is 8 km long.\n\n"
        "![route map](https://img.example/route.png)\n"
        "![distance chart](https://img.example/chart.png)\n"
    )
    assert _run_write_report(report) == 2


def test_only_some_available_images_embedded():
    report = "Text.\n\n![route map](https://img.example/route.png)\n"
    assert _run_write_report(report) == 1


def test_no_available_images_embedded():
    assert _run_write_report("Text without any images.") == 0


def test_skipped_generation_report_embeds_none():
    # The no-usable-context fallback report contains no images even though
    # pre-generated images exist.
    report = "I could not find enough source material to write a report."
    assert _run_write_report(report) == 0


def test_bare_url_mention_is_not_an_embed():
    report = "See https://img.example/route.png for details."
    assert _run_write_report(report) == 0


def test_plain_link_is_not_an_embed():
    report = "See [the route map](https://img.example/route.png) for details."
    assert _run_write_report(report) == 0


def test_every_embed_syntax_is_counted():
    url = "https://img.example/route_(1).png"
    for report in (f"![a]({url})", f"![a](<{url}>)", f'![a]({url} "Route")', f'<img alt="a" src="{url}">'):
        assert _run_write_report(report, available_images=[{"url": url}]) == 1, report


def test_no_available_images_reports_zero():
    report = "![other](https://img.example/other.png)"
    assert _run_write_report(report, available_images=[]) == 0
