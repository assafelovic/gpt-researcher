"""EditorAgent.plan_research must not propagate a missing plan date (#2508)."""
import asyncio
import importlib.util
import pathlib
import sys
import types
from datetime import datetime
from unittest.mock import patch

ROOT = pathlib.Path(__file__).resolve().parents[1]

with patch.dict(sys.modules):
    def _pkg(name, path):
        mod = types.ModuleType(name)
        mod.__path__ = [str(path)]
        sys.modules[name] = mod
        return mod

    _pkg("multi_agents", ROOT / "multi_agents")
    agents = _pkg("multi_agents.agents", ROOT / "multi_agents" / "agents")
    agents.ResearchAgent = agents.ReviewerAgent = agents.ReviserAgent = object
    _pkg("multi_agents.agents.utils", ROOT / "multi_agents" / "agents" / "utils")
    _pkg("multi_agents.memory", ROOT / "multi_agents" / "memory")

    views = types.ModuleType("multi_agents.agents.utils.views")
    views.print_agent_output = lambda *a, **k: None
    sys.modules[views.__name__] = views

    llms = types.ModuleType("multi_agents.agents.utils.llms")
    llms.call_model = None
    sys.modules[llms.__name__] = llms

    draft = types.ModuleType("multi_agents.memory.draft")
    draft.DraftState = dict
    sys.modules[draft.__name__] = draft

    draft_review = types.ModuleType("multi_agents.agents.draft_review")
    draft_review.DEFAULT_MAX_DRAFT_REVISIONS = 3
    draft_review.MaxDraftRevisionsExceededError = type(
        "MaxDraftRevisionsExceededError", (Exception,), {}
    )
    draft_review.route_draft_review = lambda *a, **k: "accept"
    sys.modules[draft_review.__name__] = draft_review

    langgraph = types.ModuleType("langgraph")
    graph = types.ModuleType("langgraph.graph")
    graph.StateGraph = object
    graph.END = "END"
    langgraph.graph = graph
    sys.modules["langgraph"] = langgraph
    sys.modules["langgraph.graph"] = graph

    path = ROOT / "multi_agents/agents/editor.py"
    spec = importlib.util.spec_from_file_location(
        "multi_agents.agents.editor", path
    )
    editor = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = editor
    spec.loader.exec_module(editor)


def _plan(plan):
    async def fake_call_model(**kwargs):
        return plan

    editor.call_model = fake_call_model
    return asyncio.run(
        editor.EditorAgent().plan_research(
            {"task": {"max_sections": 1, "model": "m"}, "initial_research": "r"}
        )
    )


def test_missing_date_defaults_to_today():
    before = datetime.now().strftime("%d/%m/%Y")
    result = _plan({"title": "T", "sections": ["A"]})
    after = datetime.now().strftime("%d/%m/%Y")
    assert result["date"] in {before, after}


def test_empty_date_defaults_to_today():
    before = datetime.now().strftime("%d/%m/%Y")
    result = _plan({"title": "T", "date": "", "sections": ["A"]})
    after = datetime.now().strftime("%d/%m/%Y")
    assert result["date"] in {before, after}


def test_provided_date_is_preserved():
    result = _plan({"title": "T", "date": "01/01/2020", "sections": ["A"]})
    assert result["date"] == "01/01/2020"
