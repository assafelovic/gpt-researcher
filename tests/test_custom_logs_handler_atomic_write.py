"""Regression tests for CustomLogsHandler JSON log durability (#2470).

A failed log write (unserializable metadata, disk error) used to truncate
the existing JSON file in place, corrupting previously saved research
events and making every subsequent write fail with JSONDecodeError.
"""

import asyncio
import importlib.util
import json
import os
import sys
import types
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]


def _load_server_utils():
    fastapi = types.ModuleType("fastapi")
    fastapi.HTTPException = type("HTTPException", (Exception,), {})
    fastapi.WebSocketDisconnect = type("WebSocketDisconnect", (Exception,), {})
    responses = types.ModuleType("fastapi.responses")
    responses.JSONResponse = type("JSONResponse", (), {})
    responses.FileResponse = type("FileResponse", (), {})
    fastapi.responses = responses

    gpt_researcher = types.ModuleType("gpt_researcher")
    gpt_researcher.GPTResearcher = type("GPTResearcher", (), {})
    document_pkg = types.ModuleType("gpt_researcher.document")
    document_mod = types.ModuleType("gpt_researcher.document.document")
    document_mod.DocumentLoader = type("DocumentLoader", (), {})
    actions = types.ModuleType("gpt_researcher.actions")
    actions.stream_output = lambda *args, **kwargs: None

    backend = types.ModuleType("backend")
    backend.__path__ = []
    backend_utils = types.ModuleType("backend.utils")
    backend_utils.write_md_to_pdf = lambda *a, **k: None
    backend_utils.write_md_to_word = lambda *a, **k: None
    backend_utils.write_text_to_md = lambda *a, **k: None
    server_pkg = types.ModuleType("backend.server")
    server_pkg.__path__ = []
    multi_agent_runner = types.ModuleType("backend.server.multi_agent_runner")

    async def run_multi_agent_task(*args, **kwargs):
        return {}

    multi_agent_runner.run_multi_agent_task = run_multi_agent_task
    ws_security = types.ModuleType("backend.server.ws_security")
    ws_security.restrict_client_mcp_configs = lambda *a, **k: None

    stubs = {
        "fastapi": fastapi,
        "fastapi.responses": responses,
        "gpt_researcher": gpt_researcher,
        "gpt_researcher.document": document_pkg,
        "gpt_researcher.document.document": document_mod,
        "gpt_researcher.actions": actions,
        "backend": backend,
        "backend.utils": backend_utils,
        "backend.server": server_pkg,
        "backend.server.multi_agent_runner": multi_agent_runner,
        "backend.server.ws_security": ws_security,
    }
    spec = importlib.util.spec_from_file_location(
        "backend.server.server_utils",
        ROOT / "backend" / "server" / "server_utils.py",
    )
    module = importlib.util.module_from_spec(spec)
    with patch.dict(sys.modules, stubs):
        spec.loader.exec_module(module)
    return module


server_utils = _load_server_utils()


def _handler(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    return server_utils.CustomLogsHandler(None, "atomic-write-test")


def _read(handler):
    with open(handler.log_file) as f:
        return json.load(f)


def test_unserializable_event_preserves_saved_events(tmp_path, monkeypatch):
    handler = _handler(tmp_path, monkeypatch)
    asyncio.run(handler.send_json({"type": "logs", "content": "first"}))
    asyncio.run(handler.send_json({"query": "q", "report": "r"}))
    before = Path(handler.log_file).read_bytes()

    try:
        asyncio.run(
            handler.send_json({"type": "logs", "content": object()})
        )
    except TypeError:
        pass
    else:  # pragma: no cover
        raise AssertionError("unserializable event should raise TypeError")

    # Previously saved events are untouched and still valid JSON.
    assert Path(handler.log_file).read_bytes() == before
    assert _read(handler)["content"]["report"] == "r"

    # A subsequent valid write succeeds instead of hitting JSONDecodeError.
    asyncio.run(handler.send_json({"type": "logs", "content": "second"}))
    events = _read(handler)["events"]
    assert [e["data"]["content"] for e in events] == ["first", "second"]
    # No temporary files are left behind.
    assert [p for p in os.listdir("outputs") if p.startswith(".tmp-log-")] == []


def test_failed_replace_preserves_saved_events(tmp_path, monkeypatch):
    handler = _handler(tmp_path, monkeypatch)
    asyncio.run(handler.send_json({"type": "logs", "content": "first"}))
    before = Path(handler.log_file).read_bytes()

    with patch.object(
        server_utils.os, "replace", side_effect=OSError("disk full")
    ):
        try:
            asyncio.run(handler.send_json({"type": "logs", "content": "x"}))
        except OSError:
            pass
        else:  # pragma: no cover
            raise AssertionError("failed replace should raise OSError")

    assert Path(handler.log_file).read_bytes() == before
    assert [p for p in os.listdir("outputs") if p.startswith(".tmp-log-")] == []

    asyncio.run(handler.send_json({"type": "logs", "content": "second"}))
    events = _read(handler)["events"]
    assert [e["data"]["content"] for e in events] == ["first", "second"]


def test_corrupt_existing_log_does_not_block_later_writes(
    tmp_path, monkeypatch
):
    handler = _handler(tmp_path, monkeypatch)
    # Simulate a file truncated by an older non-atomic write.
    Path(handler.log_file).write_text('{"timestamp": "t", "events": [{"typ')

    asyncio.run(handler.send_json({"type": "logs", "content": "recovered"}))

    data = _read(handler)
    assert [e["data"]["content"] for e in data["events"]] == ["recovered"]
