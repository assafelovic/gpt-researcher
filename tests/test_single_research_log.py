"""One research request writes one JSON log, holding both its query and its events (#2466, #2467)."""

import asyncio
import json
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from backend.server import app as app_module
from backend.server import server_utils, websocket_manager


class FakeReport:
    def __init__(self, websocket, **kwargs):
        self.websocket = websocket

    async def run(self):
        await self.websocket.send_json({"type": "logs", "content": "proof", "output": "ran"})
        for paragraph in ("# Title\n", "Body.\n"):
            await self.websocket.send_json({"type": "report", "output": paragraph})
        return "# Title\nBody.\n\n## References\n"


@pytest.fixture(autouse=True)
def offline(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(websocket_manager, "BasicReport", FakeReport)
    for name in ("write_md_to_pdf", "write_md_to_word"):
        monkeypatch.setattr(server_utils, name, AsyncMock(return_value="unused"))


async def _submit():
    socket = SimpleNamespace(send_json=AsyncMock())
    command = {"task": "one query", "report_type": "research_report", "tone": "Objective"}
    await server_utils.handle_start_command(
        socket, "start " + json.dumps(command), websocket_manager.WebSocketManager()
    )
    return socket.send_json.await_args.args[0]["output"]


def test_the_delivered_log_has_the_query_and_the_events():
    paths = asyncio.run(_submit())

    assert [str(path) for path in Path("outputs").glob("*.json")] == [paths["json"]]
    log = json.loads(Path(paths["json"]).read_text(encoding="utf-8"))
    assert log["content"]["query"] == "one query"
    assert [event["data"]["output"] for event in log["events"]] == ["ran"]
    assert Path(paths["md"]).stem == Path(paths["json"]).stem


def test_the_delivered_log_has_the_finished_report():
    paths = asyncio.run(_submit())

    content = json.loads(Path(paths["json"]).read_text(encoding="utf-8"))["content"]
    assert content["report"] == "# Title\nBody.\n\n## References\n"
    assert "output" not in content  # Not the last streamed paragraph on its own.


def test_concurrent_identical_queries_keep_separate_logs(monkeypatch):
    monkeypatch.setattr(server_utils, "time", SimpleNamespace(time=lambda: 1700000000))

    async def both():
        return await asyncio.gather(_submit(), _submit())

    first, second = asyncio.run(both())

    assert first["json"] != second["json"]
    for paths in (first, second):
        assert len(json.loads(Path(paths["json"]).read_text(encoding="utf-8"))["events"]) == 1


def test_identical_http_requests_get_distinct_ids(monkeypatch):
    ids = []

    async def fake_write_report(research_request, research_id=None):
        ids.append(research_id)
        return {}

    monkeypatch.setattr(app_module, "write_report", fake_write_report)
    request = SimpleNamespace(task="one query", generate_in_background=False)

    async def both():
        await app_module.generate_report(request, None)
        await app_module.generate_report(request, None)

    asyncio.run(both())
    assert len(set(ids)) == 2
