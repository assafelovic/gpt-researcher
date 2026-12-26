"""Identical queries submitted within the same second must not share an
output path: the second report used to silently overwrite the first
(and its JSON log), because the filename was only
``task_<second>_<md5(task)[:10]>``.
"""

import asyncio
import json
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from backend.server import server_utils as server


def test_identical_queries_in_same_second_get_distinct_reports(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    second = 1700000000
    monkeypatch.setattr(server, "time", SimpleNamespace(time=lambda: second))

    manager = SimpleNamespace(
        start_streaming=AsyncMock(side_effect=["first report", "second report"])
    )
    paths = []

    async def submit(query):
        socket = SimpleNamespace(send_json=AsyncMock())
        command = "start " + json.dumps(
            {"task": query, "report_type": "research_report"}
        )
        await server.handle_start_command(socket, command, manager)
        message = socket.send_json.await_args.args[0]
        assert message["type"] == "path"
        paths.append(message["output"])

    async def run():
        await submit("same query")
        assert Path(paths[0]["md"]).read_text() == "first report"
        await submit("same query")

    with patch.object(server, "write_md_to_pdf", new=AsyncMock(return_value="unused")), \
         patch.object(server, "write_md_to_word", new=AsyncMock(return_value="unused")):
        asyncio.run(run())

    first, second_paths = paths
    assert first["md"] != second_paths["md"]
    assert first["json"] != second_paths["json"]
    # The first client's report is still intact after the second completes.
    assert Path(first["md"]).read_text() == "first report"
    assert Path(second_paths["md"]).read_text() == "second report"
