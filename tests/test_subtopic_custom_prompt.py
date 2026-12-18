"""custom_prompt must reach the model for subtopic reports too.

generate_report checked report_type == "subtopic_report" before
custom_prompt, so a custom prompt passed to write_report() for a subtopic
report was silently dropped and the outgoing messages were identical with
and without it.
"""
import asyncio
import importlib.util
import pathlib
import sys
import types
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

_PATH = (
    pathlib.Path(__file__).resolve().parent.parent
    / "gpt_researcher"
    / "actions"
    / "report_generation.py"
)


# Drop the stubs below once loaded, so they can't leak into later tests.
@patch.dict(sys.modules)
def _load_module():
    pkg = types.ModuleType("gpt_researcher")
    pkg.__path__ = [str(_PATH.parent.parent)]
    sys.modules["gpt_researcher"] = pkg
    actions = types.ModuleType("gpt_researcher.actions")
    actions.__path__ = [str(_PATH.parent)]
    sys.modules["gpt_researcher.actions"] = actions

    for name in [
        "gpt_researcher.config",
        "gpt_researcher.config.config",
        "gpt_researcher.utils",
        "gpt_researcher.utils.llm",
        "gpt_researcher.utils.logger",
        "gpt_researcher.prompts",
        "gpt_researcher.utils.enum",
    ]:
        sys.modules[name] = types.ModuleType(name)

    sys.modules["gpt_researcher.utils.logger"].get_formatted_logger = lambda: __import__(
        "logging"
    ).getLogger("t")
    sys.modules["gpt_researcher.prompts"].PromptFamily = object
    sys.modules["gpt_researcher.prompts"].get_prompt_by_report_type = lambda *a, **k: (
        lambda *args, **kwargs: "SUBTOPIC PROMPT"
    )
    sys.modules["gpt_researcher.utils.enum"].Tone = SimpleNamespace
    sys.modules["gpt_researcher.config.config"].Config = object
    sys.modules["gpt_researcher.utils.llm"].create_chat_completion = AsyncMock(
        return_value="REPORT"
    )

    mod_name = "gpt_researcher.actions.report_generation_custom_prompt_test"
    spec = importlib.util.spec_from_file_location(mod_name, _PATH)
    mod = importlib.util.module_from_spec(spec)
    sys.modules[mod_name] = mod
    spec.loader.exec_module(mod)
    return mod


def _cfg():
    return SimpleNamespace(
        smart_llm_model="m",
        smart_llm_provider="p",
        llm_kwargs={},
        report_format="markdown",
        total_words=100,
        language="en",
        smart_token_limit=4000,
    )


def _content(mod, report_type, custom_prompt):
    async def _run():
        with patch.object(mod, "create_chat_completion", new_callable=AsyncMock) as mock_cc:
            mock_cc.return_value = "REPORT"
            await mod.generate_report(
                query="Distance",
                context="The route is 8 km long.",
                agent_role_prompt="role",
                report_type=report_type,
                tone="objective",
                report_source="web",
                websocket=None,
                cfg=_cfg(),
                main_topic="Transport",
                custom_prompt=custom_prompt,
            )
            return mock_cc.await_args.kwargs["messages"][1]["content"]

    return asyncio.run(_run())


def test_subtopic_report_keeps_custom_prompt():
    mod = _load_module()
    instruction = "Express distances in nautical miles and label them NM."
    content = _content(mod, "subtopic_report", instruction)
    assert instruction in content
    # The subtopic prompt itself, with its headers and context, stays.
    assert "SUBTOPIC PROMPT" in content


def test_subtopic_report_without_custom_prompt_is_unchanged():
    mod = _load_module()
    assert _content(mod, "subtopic_report", "") == "SUBTOPIC PROMPT"


def test_research_report_custom_prompt_still_replaces_prompt():
    mod = _load_module()
    content = _content(mod, "research_report", "Write it as a haiku.")
    assert content == "Write it as a haiku.\n\nContext: The route is 8 km long."
