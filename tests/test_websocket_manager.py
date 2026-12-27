import importlib
import os
import sys
import types
import unittest
from enum import Enum
from pathlib import Path
from unittest.mock import patch


ROOT = Path(__file__).resolve().parents[1]


def _load_websocket_manager_module():
    for path in (ROOT, ROOT / "backend"):
        path_str = str(path)
        if path_str not in sys.path:
            sys.path.insert(0, path_str)

    fastapi_module = types.ModuleType("fastapi")
    fastapi_module.WebSocket = type("WebSocket", (), {})

    report_type_module = types.ModuleType("backend.report_type")
    report_type_module.BasicReport = type("BasicReport", (), {})
    report_type_module.DetailedReport = type("DetailedReport", (), {})

    enum_module = types.ModuleType("gpt_researcher.utils.enum")

    class ReportType(Enum):
        DetailedReport = "detailed_report"

    class Tone(Enum):
        Objective = "objective"

    enum_module.ReportType = ReportType
    enum_module.Tone = Tone

    actions_module = types.ModuleType("gpt_researcher.actions")
    actions_module.stream_output = lambda *args, **kwargs: None

    multi_agent_runner_module = types.ModuleType("backend.server.multi_agent_runner")

    async def run_multi_agent_task(*args, **kwargs):
        return {"report": "stub-report"}

    multi_agent_runner_module.run_multi_agent_task = run_multi_agent_task

    server_utils_module = types.ModuleType("backend.server.server_utils")
    server_utils_module.CustomLogsHandler = type("CustomLogsHandler", (), {})

    with patch.dict(
        sys.modules,
        {
            "fastapi": fastapi_module,
            "report_type": report_type_module,
            "backend.report_type": report_type_module,
            "gpt_researcher.utils.enum": enum_module,
            "gpt_researcher.actions": actions_module,
            "backend.server.multi_agent_runner": multi_agent_runner_module,
            "backend.server.server_utils": server_utils_module,
        },
    ):
        # Popped inside the patch so the real module comes back afterwards.
        sys.modules.pop("backend.server.websocket_manager", None)
        return importlib.import_module("backend.server.websocket_manager")


class WebSocketManagerTests(unittest.IsolatedAsyncioTestCase):
    def test_websocket_manager_module_imports(self):
        module = importlib.import_module("backend.server.websocket_manager")
        self.assertTrue(hasattr(module, "WebSocketManager"))

    def test_server_app_module_imports(self):
        module = importlib.import_module("backend.server.app")
        self.assertTrue(hasattr(module, "app"))

    async def test_start_streaming_reads_config_path_from_environment(self):
        websocket_manager = _load_websocket_manager_module()
        manager = websocket_manager.WebSocketManager()
        call_kwargs = {}

        async def fake_run_agent(*args, **kwargs):
            call_kwargs.update(kwargs)
            return "stub-report"

        websocket_manager.run_agent = fake_run_agent

        with patch.dict(os.environ, {"CONFIG_PATH": "custom-config"}, clear=False):
            report = await manager.start_streaming(
                task="test-task",
                report_type="research_report",
                report_source="web",
                source_urls=[],
                document_urls=[],
                tone="Objective",
                websocket=object(),
            )

        self.assertEqual(report, "stub-report")
        self.assertEqual(call_kwargs["config_path"], "custom-config")


    async def test_run_agent_forwards_mcp_config_to_multi_agents(self):
        websocket_manager = _load_websocket_manager_module()
        captured = {}

        class FakeLogsHandler:
            def __init__(self, websocket, task):
                pass

            async def send_json(self, payload):
                captured.setdefault("sent", []).append(payload)

            def save_report(self, report):
                pass

        async def fake_run_multi_agent_task(*args, **kwargs):
            captured.update(kwargs)
            return {"report": "multi-report"}

        websocket_manager.CustomLogsHandler = FakeLogsHandler
        websocket_manager.run_multi_agent_task = fake_run_multi_agent_task

        mcp_configs = [{"name": "srv", "command": "npx", "args": ["-y", "srv"]}]
        report = await websocket_manager.run_agent(
            task="test-task",
            report_type="multi_agents",
            report_source="web",
            source_urls=[],
            document_urls=[],
            tone=websocket_manager.Tone.Objective,
            websocket=object(),
            mcp_enabled=True,
            mcp_strategy="deep",
            mcp_configs=mcp_configs,
        )

        self.assertEqual(report, "multi-report")
        self.assertEqual(captured["mcp_configs"], mcp_configs)
        self.assertEqual(captured["mcp_strategy"], "deep")

    async def test_run_agent_multi_agents_without_mcp_passes_none(self):
        websocket_manager = _load_websocket_manager_module()
        captured = {}

        class FakeLogsHandler:
            def __init__(self, websocket, task):
                pass

            async def send_json(self, payload):
                pass

            def save_report(self, report):
                pass

        async def fake_run_multi_agent_task(*args, **kwargs):
            captured.update(kwargs)
            return {"report": "multi-report"}

        websocket_manager.CustomLogsHandler = FakeLogsHandler
        websocket_manager.run_multi_agent_task = fake_run_multi_agent_task

        await websocket_manager.run_agent(
            task="test-task",
            report_type="multi_agents",
            report_source="web",
            source_urls=[],
            document_urls=[],
            tone=websocket_manager.Tone.Objective,
            websocket=object(),
            mcp_enabled=False,
            mcp_strategy="deep",
            mcp_configs=[{"name": "srv"}],
        )

        self.assertIsNone(captured["mcp_configs"])
        self.assertIsNone(captured["mcp_strategy"])


def _load_researcher_module(captured):
    """Load multi_agents/agents/researcher.py with GPTResearcher stubbed."""
    gpt_module = types.ModuleType("gpt_researcher")

    class FakeGPTResearcher:
        def __init__(self, **kwargs):
            captured.update(kwargs)

        async def conduct_research(self):
            return []

        async def write_report(self, existing_headers=None):
            return "report"

    gpt_module.GPTResearcher = FakeGPTResearcher

    colorama_module = types.ModuleType("colorama")
    colorama_module.Fore = types.SimpleNamespace(RED="")
    colorama_module.Style = types.SimpleNamespace(RESET_ALL="")

    views_module = types.ModuleType("multi_agents.agents.utils.views")
    views_module.print_agent_output = lambda *args, **kwargs: None

    package_stubs = {}
    for name in ("multi_agents", "multi_agents.agents", "multi_agents.agents.utils"):
        module = types.ModuleType(name)
        module.__path__ = []
        package_stubs[name] = module

    with patch.dict(
        sys.modules,
        {
            "gpt_researcher": gpt_module,
            "colorama": colorama_module,
            "multi_agents.agents.utils.views": views_module,
            **package_stubs,
        },
    ):
        sys.modules.pop("multi_agents.agents.researcher", None)
        spec = importlib.util.spec_from_file_location(
            "multi_agents.agents.researcher",
            ROOT / "multi_agents" / "agents" / "researcher.py",
        )
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        return module


class ResearchAgentMcpTests(unittest.IsolatedAsyncioTestCase):
    async def test_research_agent_passes_mcp_config_to_gpt_researcher(self):
        captured = {}
        researcher_module = _load_researcher_module(captured)
        mcp_configs = [{"name": "srv", "command": "npx", "args": ["-y", "srv"]}]
        agent = researcher_module.ResearchAgent(
            mcp_configs=mcp_configs, mcp_strategy="deep"
        )

        report = await agent.research(query="q")

        self.assertEqual(report, "report")
        self.assertEqual(captured["mcp_configs"], mcp_configs)
        self.assertEqual(captured["mcp_strategy"], "deep")


if __name__ == "__main__":
    unittest.main()
