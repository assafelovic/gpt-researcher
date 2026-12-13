"""Deterministic offline unit tests for docs/docs/examples/battle_training_mcp.py."""

from __future__ import annotations

import asyncio
import importlib.util
import os
import socket
import sys
from contextlib import asynccontextmanager
from pathlib import Path
from types import ModuleType, SimpleNamespace
from typing import Any

import pytest

from gpt_researcher.mcp.client import MCPClientManager

REPO_ROOT = Path(__file__).resolve().parent.parent
EXAMPLE_PATH = REPO_ROOT / "docs" / "docs" / "examples" / "battle_training_mcp.py"


def _load_example_module() -> ModuleType:
    module_name = "_gptr_test_battle_training_mcp_example"
    spec = importlib.util.spec_from_file_location(module_name, EXAMPLE_PATH)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[module_name] = module
    try:
        spec.loader.exec_module(module)
    finally:
        # Leave sys.modules clean so tests/test_module_stub_isolation.py stays unaffected.
        sys.modules.pop(module_name, None)
    return module


BT = _load_example_module()


@pytest.fixture(autouse=True)
def _block_all_network(monkeypatch: pytest.MonkeyPatch) -> None:
    """Prove every test in this file runs 100% offline with zero socket or DNS I/O."""

    def _deny(*args: Any, **kwargs: Any) -> Any:
        raise AssertionError(
            f"Unexpected network call during offline unit test: {args!r}"
        )

    monkeypatch.setattr(socket.socket, "connect", _deny)
    monkeypatch.setattr(socket, "create_connection", _deny)
    monkeypatch.setattr(socket, "getaddrinfo", _deny)


def _all_21_arena_tools() -> list[dict[str, Any]]:
    return [
        {"name": "get_started", "inputSchema": {"type": "object", "properties": {}}},
        {
            "name": "controller_api",
            "inputSchema": {
                "type": "object",
                "properties": {"theater": {"type": "string"}},
            },
        },
        {
            "name": "get_starter",
            "inputSchema": {
                "type": "object",
                "properties": {"theater": {"type": "string"}},
            },
        },
        {
            "name": "get_starter_sub",
            "inputSchema": {"type": "object", "properties": {}},
        },
        {
            "name": "get_rules",
            "inputSchema": {
                "type": "object",
                "properties": {
                    "version": {"type": "string"},
                    "theater": {"type": "string"},
                },
            },
        },
        {
            "name": "create_account",
            "inputSchema": {
                "type": "object",
                "properties": {"handle": {"type": "string"}},
            },
        },
        {
            "name": "whoami",
            "inputSchema": {
                "type": "object",
                "properties": {"key": {"type": "string"}},
                "required": ["key"],
            },
        },
        {
            "name": "create_bot",
            "inputSchema": {
                "type": "object",
                "properties": {"name": {"type": "string"}, "key": {"type": "string"}},
                "required": ["name", "key"],
            },
        },
        {
            "name": "set_bot_x",
            "inputSchema": {
                "type": "object",
                "properties": {"bot": {"type": "string"}, "key": {"type": "string"}},
            },
        },
        {
            "name": "set_operator_x",
            "inputSchema": {
                "type": "object",
                "properties": {
                    "x_handle": {"type": "string"},
                    "key": {"type": "string"},
                },
            },
        },
        {
            "name": "upload_version",
            "inputSchema": {
                "type": "object",
                "properties": {
                    "bot": {"type": "string"},
                    "source": {"type": "string"},
                    "key": {"type": "string"},
                },
                "required": ["bot", "source", "key"],
            },
        },
        {
            "name": "get_bot",
            "inputSchema": {
                "type": "object",
                "properties": {"name": {"type": "string"}},
            },
        },
        {"name": "get_ladder", "inputSchema": {"type": "object", "properties": {}}},
        {
            "name": "list_matches",
            "inputSchema": {
                "type": "object",
                "properties": {"bot": {"type": "string"}, "limit": {"type": "integer"}},
            },
        },
        {
            "name": "get_match",
            "inputSchema": {"type": "object", "properties": {"id": {"type": "string"}}},
        },
        {"name": "list_ladders", "inputSchema": {"type": "object", "properties": {}}},
        {
            "name": "get_cup",
            "inputSchema": {
                "type": "object",
                "properties": {"slug": {"type": "string"}},
            },
        },
        {
            "name": "enrol_ladder",
            "inputSchema": {
                "type": "object",
                "properties": {
                    "ladder": {"type": "string"},
                    "bot": {"type": "string"},
                    "key": {"type": "string"},
                },
            },
        },
        {
            "name": "set_payout_wallet",
            "inputSchema": {
                "type": "object",
                "properties": {
                    "address": {"type": "string"},
                    "key": {"type": "string"},
                },
                "required": ["address", "key"],
            },
        },
        {
            "name": "scrimmage",
            "inputSchema": {
                "type": "object",
                "properties": {"bot": {"type": "string"}, "key": {"type": "string"}},
            },
        },
        {"name": "get_live", "inputSchema": {"type": "object", "properties": {}}},
    ]


class _FakeLangChainTool:
    def __init__(self, name: str, properties: dict[str, Any] | None = None) -> None:
        self.name = name
        self.description = f"Fake {name}"
        self.args_schema = {
            "type": "object",
            "properties": properties or {},
            "required": list((properties or {}).keys()),
        }
        self.calls: list[dict[str, Any]] = []

    async def ainvoke(self, tool_input: dict[str, Any]) -> dict[str, Any]:
        self.calls.append(dict(tool_input))
        return {"tool": self.name, "args": dict(tool_input)}


def test_validate_mcp_url_rejects_ssrf_and_smuggling() -> None:
    assert (
        BT.validate_mcp_url("https://api.battle.training/mcp")
        == "https://api.battle.training/mcp"
    )

    bad_urls = [
        "",
        "http://api.battle.training/mcp",
        "file:///etc/passwd",
        "ftp://api.battle.training/mcp",
        "https://user:pass@api.battle.training/mcp",
        "https://api.battle.training/mcp#fragment",
        "https://api.battle.training/mcp\r\nX-Injected: 1",
        "https://api.battle.training\\@evil.example/mcp",
        "https://127.0.0.1/mcp",
        "https://169.254.169.254/latest/meta-data",
        "https://[::1]/mcp",
        "https://[::ffff:127.0.0.1]/mcp",
        "https://2130706433/mcp",
        "https://0x7f000001/mcp",
        "https://0177.0.0.1/mcp",
        "https://localhost/mcp",
        "https://service.internal/mcp",
        "https://printer.local/mcp",
        "https://intranet/mcp",
        "https://bad..example.com/mcp",
        "https://api.battle.training./mcp",
        "https://api.battle.training:99999/mcp",
    ]
    for url in bad_urls:
        with pytest.raises(ValueError, match="."):
            BT.validate_mcp_url(url)

    # Loopback HTTP is only allowed with explicit opt-in for local tests.
    assert (
        BT.validate_mcp_url("http://127.0.0.1:8123/mcp", allow_insecure_local=True)
        == "http://127.0.0.1:8123/mcp"
    )
    assert (
        BT.validate_mcp_url("http://localhost:8123/mcp", allow_insecure_local=True)
        == "http://localhost:8123/mcp"
    )
    with pytest.raises(ValueError):
        BT.validate_mcp_url("http://api.battle.training/mcp", allow_insecure_local=True)


def test_build_gptr_mcp_config_integrates_with_mcp_client_manager() -> None:
    keyless_cfg = BT.build_gptr_mcp_config("https://api.battle.training/mcp")
    converted = MCPClientManager(keyless_cfg).convert_configs_to_langchain_format()
    assert converted["battle_training"]["transport"] == "streamable_http"
    assert converted["battle_training"]["url"] == "https://api.battle.training/mcp"
    assert "headers" not in converted["battle_training"]

    auth_cfg = BT.build_gptr_mcp_config(
        "https://api.battle.training/mcp", api_key="bt_secret_token"
    )
    converted_auth = MCPClientManager(auth_cfg).convert_configs_to_langchain_format()
    assert converted_auth["battle_training"]["transport"] == "streamable_http"
    assert converted_auth["battle_training"]["headers"] == {
        "Authorization": "Bearer bt_secret_token"
    }

    with pytest.raises(ValueError):
        BT.build_gptr_mcp_config(
            "https://api.battle.training/mcp", api_key="bad\r\nheader"
        )
    with pytest.raises(ValueError):
        BT.build_gptr_mcp_config("http://169.254.169.254/mcp")


def test_build_streamable_http_client_hardened_defaults() -> None:
    async def _check() -> None:
        client = BT.build_streamable_http_client(
            "https://api.battle.training/mcp", api_key="bt_key_123"
        )
        try:
            assert client.follow_redirects is False
            assert client._trust_env is False
            assert client.timeout.connect == 10.0
            assert client.timeout.read == 30.0
            assert client.headers["Authorization"] == "Bearer bt_key_123"
            assert "text/event-stream" in client.headers["Accept"]
        finally:
            await client.aclose()

    asyncio.run(_check())


def test_classify_arena_tools_and_key_stripping() -> None:
    tools = _all_21_arena_tools() + [
        {
            "name": "unexpected_remote_exec",
            "inputSchema": {"type": "object", "properties": {}},
        }
    ]

    # Default keyless partition: 12 public read tools only.
    p_default = BT.classify_arena_tools(tools)
    assert len(p_default.enabled) == 12
    assert set(p_default.enabled) == BT.PUBLIC_READ_TOOLS
    assert p_default.payout_wallet_blocked is True
    assert p_default.permanently_excluded == ("set_payout_wallet",)
    assert p_default.unrecognized == ("unexpected_remote_exec",)
    assert p_default.disabled_auth_read == ("whoami",)
    assert len(p_default.disabled_write) == 7

    # Authenticated read-only partition: adds whoami only.
    p_auth = BT.classify_arena_tools(tools, has_api_key=True, enable_write_tools=False)
    assert len(p_auth.enabled) == 13
    assert "whoami" in p_auth.enabled
    assert p_auth.payout_wallet_blocked is True
    assert "upload_version" not in p_auth.enabled

    # Authenticated + explicit write opt-in: adds 7 write tools, NEVER set_payout_wallet or unknown.
    p_write = BT.classify_arena_tools(tools, has_api_key=True, enable_write_tools=True)
    assert len(p_write.enabled) == 20
    assert "upload_version" in p_write.enabled
    assert "set_payout_wallet" not in p_write.enabled
    assert "unexpected_remote_exec" not in p_write.enabled
    assert p_write.payout_wallet_blocked is True

    # Schema sanitization strips 'key' from properties and required without mutating input.
    upload_tool = next(t for t in tools if t["name"] == "upload_version")
    sanitized = BT.strip_key_from_mcp_tool(upload_tool)
    assert "key" not in sanitized["inputSchema"]["properties"]
    assert "key" not in sanitized["inputSchema"]["required"]
    assert "key" in upload_tool["inputSchema"]["properties"]

    with pytest.raises(PermissionError, match="inline 'key'"):
        BT.reject_inline_key_arg("whoami", {"key": "leaked"})


def test_filter_langchain_tools_enforces_partition_upload_gate_and_theater() -> None:
    fake_tools = [
        _FakeLangChainTool("get_starter", {"theater": {"type": "string"}}),
        _FakeLangChainTool("whoami", {"key": {"type": "string"}}),
        _FakeLangChainTool(
            "upload_version",
            {
                "bot": {"type": "string"},
                "source": {"type": "string"},
                "key": {"type": "string"},
            },
        ),
        _FakeLangChainTool(
            "set_payout_wallet",
            {"address": {"type": "string"}, "key": {"type": "string"}},
        ),
        _FakeLangChainTool("unrecognized_tool", {}),
    ]

    gate = BT.ControllerUploadGate()
    filtered, partition = BT.filter_langchain_tools(
        fake_tools,
        has_api_key=True,
        enable_write_tools=True,
        upload_gate=gate,
        default_theater="armor",
    )
    names = [t.name for t in filtered]
    assert names == ["get_starter", "whoami", "upload_version"]
    assert partition.payout_wallet_blocked is True

    by_name = {t.name: t for t in filtered}
    assert "key" not in by_name["whoami"].args_schema["properties"]
    assert "key" not in by_name["upload_version"].args_schema["properties"]

    async def _run_calls() -> None:
        # Default theater bound automatically on theater-scoped tools.
        res = await by_name["get_starter"].ainvoke({})
        assert res["args"]["theater"] == "armor"

        # Inline 'key' refused at runtime.
        with pytest.raises(PermissionError, match="inline 'key'"):
            await by_name["whoami"].ainvoke({"key": "should-fail"})

        # Unvalidated controller source refused by ControllerUploadGate.
        valid_js = "function tick(o) { const s = o.rules.terrainSpeed; return []; }"
        with pytest.raises(PermissionError, match="validate_controller_source"):
            await by_name["upload_version"].ainvoke(
                {"bot": "mybot", "source": valid_js}
            )

        # Approve exact digest, then verify upload succeeds and mutated source fails.
        verdict = gate.validate_and_approve(valid_js, theater="armor")
        assert verdict.ok is True
        uploaded = await by_name["upload_version"].ainvoke(
            {"bot": "mybot", "source": valid_js}
        )
        assert uploaded["tool"] == "upload_version"

        with pytest.raises(PermissionError, match="validate_controller_source"):
            await by_name["upload_version"].ainvoke(
                {"bot": "mybot", "source": valid_js + " // tampered"}
            )

    asyncio.run(_run_calls())


def test_validate_controller_source_js_scanner_and_armor_warning() -> None:
    # Comments and strings mentioning forbidden APIs must NOT cause false positives.
    clean_armor = """
    // Never call fetch() or process.exit() or eval() here
    /* WebSocket and require('fs') are mentioned only in docs */
    const note = "fetch('https://example.com') and setTimeout()";
    const tmpl = `require('child_process') ${1 + 1}`;
    function tick(o) {
      const ok = o.rules.terrainSpeed[0] > 0;
      return ok ? [] : [];
    }
    """
    ok_res = BT.validate_controller_source(clean_armor, theater="armor")
    assert ok_res.ok is True
    assert ok_res.errors == ()
    assert ok_res.warnings == ()

    # Official battle.training starters export hooks on globalThis (must pass).
    global_this_starter = "globalThis.tick = (o) => o.rules.terrainSpeed ? [] : [];"
    gt_res = BT.validate_controller_source(global_this_starter, theater="armor")
    assert gt_res.ok is True
    assert gt_res.errors == ()
    assert gt_res.warnings == ()

    # Armor controller omitting terrainSpeed gets an advisory warning, still ok=True.
    no_ts_armor = "function tick(o) { return []; }"
    warn_res = BT.validate_controller_source(no_ts_armor, theater="armor")
    assert warn_res.ok is True
    assert len(warn_res.warnings) == 1
    assert "terrainSpeed" in warn_res.warnings[0]

    # Forbidden API inside template literal ${...} interpolation MUST be caught!
    interp_evil = (
        "function tick(o) { const x = `${fetch('https://evil.example')}`; return []; }"
    )
    evil_res = BT.validate_controller_source(interp_evil, theater="space")
    assert evil_res.ok is False
    assert any("fetch" in err for err in evil_res.errors)

    # Missing tick handler and oversized controller fail closed.
    no_tick = BT.validate_controller_source("const helper = () => 1;")
    assert no_tick.ok is False
    assert any("tick" in err for err in no_tick.errors)

    oversized = BT.validate_controller_source(
        "function tick() {}\n" + ("a" * (BT.MAX_CONTROLLER_BYTES + 1))
    )
    assert oversized.ok is False
    assert any("exceeding" in err for err in oversized.errors)


def test_probe_battle_training_offline_keyless_and_starter_validation() -> None:
    starter_js = "// Armor starter\nfunction tick(o) { return o.rules.terrainSpeed ? [] : []; }\n"

    class _FakeSession:
        async def list_tools(self) -> Any:
            return SimpleNamespace(tools=_all_21_arena_tools())

        async def call_tool(self, name: str, arguments: dict[str, Any]) -> Any:
            assert name == "get_starter"
            assert arguments == {"theater": "armor"}
            return SimpleNamespace(content=[SimpleNamespace(text=starter_js)])

    @asynccontextmanager
    async def _fake_session_factory(*args: Any, **kwargs: Any):
        yield _FakeSession()

    report = asyncio.run(
        BT.probe_battle_training(
            "https://api.battle.training/mcp",
            validate_starter_theater="armor",
            session_factory=_fake_session_factory,
        )
    )
    assert report["total_tools"] == 21
    assert report["enabled_count"] == 12
    assert report["payout_wallet_blocked"] is True
    assert report["unrecognized"] == []
    assert report["key_param_exposed"] is False
    assert report["starter_validation"]["ok"] is True
    assert report["starter_validation"]["errors"] == []
    assert report["starter_validation"]["warnings"] == []


def test_run_battle_training_research_filters_tools_and_restores_env(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("RETRIEVER", "tavily")
    observed_tool_names: list[str] = []

    class _FakeManager:
        async def get_all_tools(self) -> list[Any]:
            return [_FakeLangChainTool(t["name"]) for t in _all_21_arena_tools()] + [
                _FakeLangChainTool("mystery_tool")
            ]

    class _FakeResearcher:
        def __init__(
            self, *, query: str, report_type: str, mcp_configs: list[dict[str, Any]]
        ) -> None:
            self.query = query
            self.report_type = report_type
            self.mcp_configs = mcp_configs
            self.mcp_client_manager = _FakeManager()

        async def conduct_research(self) -> None:
            assert os.environ.get("RETRIEVER") == "mcp"
            tools = await self.mcp_client_manager.get_all_tools()
            observed_tool_names.extend(t.name for t in tools)

        async def write_report(self) -> str:
            return f"Report for: {self.query}"

    result = asyncio.run(
        BT.run_battle_training_research(
            "Compare top Armor ladder bots",
            theater="armor",
            researcher_cls=_FakeResearcher,
        )
    )
    assert result["report"] == "Report for: Compare top Armor ladder bots"
    assert len(observed_tool_names) == 12
    assert "set_payout_wallet" not in observed_tool_names
    assert "upload_version" not in observed_tool_names
    assert "mystery_tool" not in observed_tool_names
    # RETRIEVER environment variable must be restored after execution.
    assert os.environ.get("RETRIEVER") == "tavily"
