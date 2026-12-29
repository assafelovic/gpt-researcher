"""Turning LangSmith tracing off must work while LANGCHAIN_API_KEY is set.

multi_agents/main.py (which the backend server also imports) and
deep_agents/main.py enable tracing as soon as the key is present. They did so
even with an explicit LANGCHAIN_TRACING_V2=false, so prompts, scraped pages and
local documents were still uploaded.
"""

import os
import runpy
import sys
import types
from pathlib import Path
from unittest.mock import patch

import pytest

ROOT = Path(__file__).resolve().parents[1]
ENTRY_POINTS = ["multi_agents/main.py", "deep_agents/main.py"]


@pytest.fixture(params=ENTRY_POINTS)
def tracing_after_start(request, monkeypatch):
    """Run an entry point with stubbed agents; return LANGCHAIN_TRACING_V2 as it left it."""
    stub = types.ModuleType("stub")
    stub.ChiefEditorAgent = stub.build_agent = stub.Config = object
    stub.Tone = types.SimpleNamespace(Objective="objective")
    for name in ("multi_agents.agents", "deep_agents.agent", "gpt_researcher.config", "gpt_researcher.utils.enum"):
        monkeypatch.setitem(sys.modules, name, stub)
    monkeypatch.setattr(sys, "path", list(sys.path))
    monkeypatch.setattr("dotenv.load_dotenv", lambda: False)
    for name in list(os.environ):
        if name.startswith(("LANGCHAIN_", "LANGSMITH_", "MONOCLE_")):
            monkeypatch.delenv(name)

    def start(**env):
        with patch.dict(os.environ, env):
            runpy.run_path(str(ROOT / request.param), run_name="_tracing_opt_out_test")
            return os.environ.get("LANGCHAIN_TRACING_V2")

    return start


@pytest.mark.parametrize("value", ["false", "False", "0", "off", '"false"'])
def test_explicit_opt_out_is_kept(tracing_after_start, value):
    assert tracing_after_start(LANGCHAIN_API_KEY="key", LANGCHAIN_TRACING_V2=value) == value


def test_langsmith_named_opt_out_is_kept(tracing_after_start):
    # LangSmith reads LANGCHAIN_TRACING_V2 before LANGSMITH_TRACING, so it must stay unset.
    assert tracing_after_start(LANGCHAIN_API_KEY="key", LANGSMITH_TRACING="false") is None


@pytest.mark.parametrize(
    "env",
    [{}, {"LANGCHAIN_TRACING_V2": ""}, {"LANGCHAIN_TRACING_V2": "True"}, {"LANGSMITH_TRACING": "true"}],
    ids=["unset", "empty", "True", "langsmith-true"],
)
def test_api_key_still_enables_tracing_otherwise(tracing_after_start, env):
    assert tracing_after_start(LANGCHAIN_API_KEY="key", **env) == "true"


def test_no_api_key_leaves_tracing_alone(tracing_after_start):
    assert tracing_after_start() is None
