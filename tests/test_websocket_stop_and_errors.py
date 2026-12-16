"""The websocket loop reports failures clearly and can stop a running task."""
import asyncio
import sys
import types
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))


class FakeSocket:
    """Scripted incoming messages, recorded outgoing ones."""

    def __init__(self):
        self.incoming = asyncio.Queue()
        self.sent = []
        self.state = types.SimpleNamespace()

    async def receive_text(self):
        message = await self.incoming.get()
        if message is None:
            from fastapi import WebSocketDisconnect

            raise WebSocketDisconnect(code=1000)
        return message

    async def send_json(self, data):
        self.sent.append(data)

    async def send_text(self, data):
        self.sent.append(data)

    async def wait_for(self, predicate, timeout=2):
        async def poll():
            while not any(predicate(m) for m in self.sent):
                await asyncio.sleep(0.01)

        await asyncio.wait_for(poll(), timeout)


def is_log(content):
    return lambda m: isinstance(m, dict) and m.get("type") == "logs" and m.get("content") == content


async def close(socket, loop):
    socket.incoming.put_nowait(None)
    with pytest.raises(Exception):
        await asyncio.wait_for(loop, 2)


async def test_stop_cancels_the_running_task(monkeypatch):
    from server import server_utils

    started = asyncio.Event()
    cancelled = asyncio.Event()

    async def fake_start(websocket, data, manager):
        started.set()
        try:
            await asyncio.sleep(60)
        except asyncio.CancelledError:
            cancelled.set()
            raise

    monkeypatch.setattr(server_utils, "handle_start_command", fake_start)
    socket = FakeSocket()
    loop = asyncio.create_task(server_utils.handle_websocket_communication(socket, manager=None))

    socket.incoming.put_nowait('start {"task": "x"}')
    await asyncio.wait_for(started.wait(), 2)
    socket.incoming.put_nowait("stop")
    await socket.wait_for(is_log("stopped"))

    assert cancelled.is_set()
    stopped = next(m for m in socket.sent if is_log("stopped")(m))
    assert stopped["output"] == "Research stopped."
    # Stop is not reported as "task already running".
    assert not any(is_log("warning")(m) for m in socket.sent)

    # A new run can start on the same socket afterwards.
    started.clear()
    socket.incoming.put_nowait('start {"task": "y"}')
    await asyncio.wait_for(started.wait(), 2)
    await close(socket, loop)


async def test_stop_with_nothing_running_says_so():
    from server import server_utils

    socket = FakeSocket()
    loop = asyncio.create_task(server_utils.handle_websocket_communication(socket, manager=None))
    socket.incoming.put_nowait("stop")
    await socket.wait_for(is_log("stopped"))

    assert socket.sent[-1]["output"] == "No research is running."
    await close(socket, loop)


async def test_a_failed_task_reports_its_root_cause(monkeypatch):
    from server import server_utils

    async def fake_start(websocket, data, manager):
        try:
            raise PermissionError("Error code: 401 - invalid api key")
        except PermissionError as cause:
            raise RuntimeError("Failed to get response from azure_openai API") from cause

    monkeypatch.setattr(server_utils, "handle_start_command", fake_start)
    socket = FakeSocket()
    loop = asyncio.create_task(server_utils.handle_websocket_communication(socket, manager=None))
    socket.incoming.put_nowait('start {"task": "x"}')
    await socket.wait_for(is_log("error"))

    error = next(m for m in socket.sent if is_log("error")(m))
    assert error["output"] == (
        "Error: Failed to get response from azure_openai API: Error code: 401 - invalid api key"
    )
    await close(socket, loop)


def test_describe_error_does_not_repeat_a_cause_already_in_the_message():
    from server.server_utils import describe_error

    cause = ValueError("Error code: 404 - DeploymentNotFound")
    error = RuntimeError(f"Failed to get response from azure_openai API: {cause}")
    error.__cause__ = cause
    assert describe_error(error) == "Failed to get response from azure_openai API: Error code: 404 - DeploymentNotFound"

    assert describe_error(KeyError()) == "KeyError"
    assert len(describe_error(RuntimeError("x" * 2000))) <= 501
