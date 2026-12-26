"""Stopping a run over the websocket, and what the client is told when one fails. :-)"""
import asyncio
import json
import types
from pathlib import Path

import pytest
from fastapi import WebSocketDisconnect

from backend.server import server_utils


class FakeSocket:
    def __init__(self):
        self.incoming = asyncio.Queue()
        self.sent = []
        self.state = types.SimpleNamespace()

    async def receive_text(self):
        message = await self.incoming.get()
        if message is None:
            raise WebSocketDisconnect(code=1000)
        return message

    async def send_json(self, data):
        self.sent.append(data)

    def logs(self, content):
        return [m["output"] for m in self.sent if m.get("type") == "logs" and m.get("content") == content]

    async def wait_for_log(self, content, count=1):
        async with asyncio.timeout(2):
            while len(self.logs(content)) < count:
                await asyncio.sleep(0.005)


class FakeManager:
    """Streams part of a report, then waits like a slow model call."""

    def __init__(self):
        self.runs = []
        self.hang = True
        self.cancelled = 0
        self.writing = asyncio.Event()

    async def start_streaming(self, task, *args, logs_handler, **kwargs):
        self.runs.append((task, logs_handler))
        await logs_handler.send_json({"type": "report", "output": "# Half a report"})
        self.writing.set()
        if self.hang:
            try:
                await asyncio.sleep(60)
            except asyncio.CancelledError:
                self.cancelled += 1
                raise
        return "# Whole report"


def start(task):
    return "start " + json.dumps({"task": task, "report_type": "research_report", "tone": "Objective"})


@pytest.fixture
async def session(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    socket, manager = FakeSocket(), FakeManager()
    loop = asyncio.create_task(server_utils.handle_websocket_communication(socket, manager))
    yield socket, manager, loop
    socket.incoming.put_nowait(None)
    await asyncio.gather(loop, return_exceptions=True)


async def test_stop_cancels_the_run_and_leaves_no_finished_looking_report(session):
    socket, manager, _ = session
    socket.incoming.put_nowait(start("first"))
    await asyncio.wait_for(manager.writing.wait(), 2)
    socket.incoming.put_nowait("stop")
    await socket.wait_for_log("stopped")

    assert manager.cancelled == 1
    assert socket.logs("stopped") == ["Research stopped."]
    assert not [m for m in socket.sent if m.get("type") == "path"]
    [log_file] = Path("outputs").iterdir()
    log = json.loads(log_file.read_text())
    assert log["events"][-1]["data"]["content"] == "stopped"
    assert log["content"]["report"] == ""


async def test_a_new_run_works_on_the_same_socket_without_leftovers(session, monkeypatch):
    async def fake_files(report, filename):
        return {"md": f"outputs/{filename}.md"}

    monkeypatch.setattr(server_utils, "generate_report_files", fake_files)
    socket, manager, _ = session
    socket.incoming.put_nowait(start("first"))
    await asyncio.wait_for(manager.writing.wait(), 2)
    await socket.state.human_feedback.put('{"type": "human_feedback", "content": "stale"}')
    socket.incoming.put_nowait("stop")
    await socket.wait_for_log("stopped")

    manager.hang = False
    socket.incoming.put_nowait(start("second"))
    async with asyncio.timeout(2):
        while not any(m.get("type") == "path" for m in socket.sent):
            await asyncio.sleep(0.005)
    assert [task for task, _ in manager.runs] == ["first", "second"]
    assert not socket.logs("warning")
    assert socket.state.human_feedback.empty()

    # A worker of the stopped run that reports late must not reach the client.
    sent = len(socket.sent)
    await manager.runs[0][1].send_json({"type": "report", "output": "late"})
    assert len(socket.sent) == sent


async def test_stop_with_nothing_running_says_so(session):
    socket, _, _ = session
    socket.incoming.put_nowait("stop")
    await socket.wait_for_log("stopped")
    assert socket.logs("stopped") == ["No research is running."]


async def test_closing_the_socket_cancels_the_run(session):
    socket, manager, loop = session
    socket.incoming.put_nowait(start("first"))
    await asyncio.wait_for(manager.writing.wait(), 2)
    socket.incoming.put_nowait(None)
    with pytest.raises(WebSocketDisconnect):
        await asyncio.wait_for(loop, 2)
    await asyncio.sleep(0)
    assert manager.cancelled == 1


async def test_a_run_that_is_slow_to_stop_does_not_block_the_socket(session, monkeypatch):
    monkeypatch.setattr(server_utils, "STOP_TIMEOUT_SECONDS", 0.01)
    release, started = asyncio.Event(), asyncio.Event()

    async def stubborn(*args):
        started.set()
        try:
            await asyncio.sleep(60)
        finally:
            await release.wait()

    monkeypatch.setattr(server_utils, "handle_start_command", stubborn)
    socket, _, _ = session
    socket.incoming.put_nowait(start("first"))
    await asyncio.wait_for(started.wait(), 2)
    socket.incoming.put_nowait("stop")
    await socket.wait_for_log("stopped")
    assert "still finishing" in socket.logs("stopped")[0]
    release.set()


async def test_a_cleanup_error_after_stop_is_not_reported_as_a_failed_run(session, monkeypatch):
    started = asyncio.Event()

    async def fails_while_stopping(*args):
        started.set()
        try:
            await asyncio.sleep(60)
        except asyncio.CancelledError:
            raise RuntimeError("connection already closed")

    monkeypatch.setattr(server_utils, "handle_start_command", fails_while_stopping)
    socket, _, _ = session
    socket.incoming.put_nowait(start("first"))
    await asyncio.wait_for(started.wait(), 2)
    socket.incoming.put_nowait("stop")
    await socket.wait_for_log("stopped")
    assert not socket.logs("error")


async def test_a_failed_run_reports_the_reason_without_the_key(session, monkeypatch):
    monkeypatch.setenv("SOME_PROVIDER_API_KEY", "abcd-secret-1234")

    async def fails(*args):
        raise RuntimeError("Failed to get response from openai API") from ValueError(
            "401: invalid key abcd-secret-1234"
        )

    monkeypatch.setattr(server_utils, "handle_start_command", fails)
    socket, _, _ = session
    socket.incoming.put_nowait(start("first"))
    await socket.wait_for_log("error")
    assert socket.logs("error") == [
        "Error: Failed to get response from openai API: 401: invalid key [hidden]"
    ]


def test_describe_error_is_short_and_does_not_repeat_itself():
    error = RuntimeError("request failed: 404")
    error.__cause__ = ValueError("404")
    assert server_utils.describe_error(error) == "request failed: 404"
    assert server_utils.describe_error(KeyError()) == "KeyError"
    assert len(server_utils.describe_error(ValueError("x" * 2000))) == server_utils.MAX_ERROR_LENGTH
