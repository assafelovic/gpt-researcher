"""Regression: a caller-supplied ``temperature`` must not collide with the
explicit ``temperature=`` argument of internal LLM calls.

``GPTResearcher(query=..., temperature=0.1)`` forwards the value through
``**kwargs``. ``choose_agent`` also passes ``temperature=0.15`` explicitly,
so the call raised ``TypeError: got multiple values for keyword argument
'temperature'`` before the LLM was ever invoked and agent selection silently
fell back to the Default Agent. The smart-LLM fallback in
``generate_sub_queries`` had the same collision and raised instead of
recovering.
"""

from __future__ import annotations

import asyncio
import json
from pathlib import Path
from types import ModuleType, SimpleNamespace

ROOT = Path(__file__).resolve().parents[1]


def _load(rel, replacements, namespace):
    src = (ROOT / rel).read_text()
    for old, new in replacements:
        src = src.replace(old, new)
    mod = ModuleType("module_under_test")
    mod.__dict__.update(namespace)
    exec(compile(src, str(ROOT / rel), "exec"), mod.__dict__)
    return mod


def test_choose_agent_accepts_temperature_kwarg():
    calls = []

    async def fake_create_chat_completion(**kwargs):
        calls.append(kwargs)
        return json.dumps({"server": "Weather Agent", "agent_role_prompt": "role"})

    class PromptFamily:
        @staticmethod
        def auto_agent_instructions():
            return "system"

    agent_creator = _load(
        "gpt_researcher/actions/agent_creator.py",
        [
            ("from ..prompts import PromptFamily\n", ""),
            ("from ..utils.llm import create_chat_completion\n", ""),
            ("import json_repair\n", ""),
        ],
        {
            "PromptFamily": PromptFamily,
            "create_chat_completion": fake_create_chat_completion,
            "json_repair": SimpleNamespace(loads=json.loads),
        },
    )
    cfg = SimpleNamespace(
        smart_llm_model="m", smart_llm_provider="p", llm_kwargs={}
    )

    server, _ = asyncio.run(
        agent_creator.choose_agent("weather", cfg, temperature=0.1)
    )

    assert server == "Weather Agent"
    assert calls[0]["temperature"] == 0.1


def test_generate_sub_queries_fallback_accepts_temperature_kwarg():
    calls = []

    async def fake_create_chat_completion(**kwargs):
        calls.append(kwargs)
        if kwargs["model"] == "strategic":
            raise RuntimeError("planner down")
        return json.dumps(["q1", "q2"])

    class PromptFamily:
        @staticmethod
        def generate_search_queries_prompt(*args, **kwargs):
            return "prompt"

    query_processing = _load(
        "gpt_researcher/actions/query_processing.py",
        [
            ("import json_repair\n", ""),
            ("from gpt_researcher.llm_provider.generic.base import ReasoningEfforts\n", ""),
            ("from ..config import Config\n", ""),
            ("from ..prompts import PromptFamily\n", ""),
            ("from ..utils.llm import create_chat_completion\n", ""),
            ("from ..utils.research_cache import cached_retriever_search\n", ""),
        ],
        {
            "PromptFamily": PromptFamily,
            "create_chat_completion": fake_create_chat_completion,
            "json_repair": SimpleNamespace(loads=json.loads),
            "Config": object,
            "ReasoningEfforts": SimpleNamespace(
                Medium=SimpleNamespace(value="medium")
            ),
        },
    )
    cfg = SimpleNamespace(
        strategic_llm_model="strategic",
        strategic_llm_provider="p",
        strategic_token_limit=100,
        smart_llm_model="smart",
        smart_llm_provider="p",
        smart_token_limit=100,
        temperature=0.4,
        llm_kwargs={},
        max_iterations=3,
    )

    queries = asyncio.run(
        query_processing.generate_sub_queries(
            "weather", "", "research", [], cfg,
            prompt_family=PromptFamily, temperature=0.1,
        )
    )

    assert queries == ["q1", "q2"]
    assert calls[-1]["model"] == "smart"
    assert calls[-1]["temperature"] == 0.1
