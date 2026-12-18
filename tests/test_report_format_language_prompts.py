"""Configured REPORT_FORMAT/LANGUAGE must reach every report prompt (#2506)."""
import asyncio

from gpt_researcher.actions import report_generation as rg
from gpt_researcher.config.config import Config
from gpt_researcher.prompts import PromptFamily


def _config():
    cfg = Config()
    cfg.report_format = "IEEE"
    cfg.language = "spanish"
    return cfg


def test_outline_prompt_uses_configured_language():
    prompt = PromptFamily.generate_outline_report_prompt(
        "q", "ctx", "web", language="spanish"
    )
    assert "spanish" in prompt


def test_introduction_and_conclusion_use_configured_report_format(monkeypatch):
    sent = []

    async def record(messages, **kwargs):
        sent.append(messages[-1]["content"])
        return ""

    monkeypatch.setattr(rg, "create_chat_completion", record)
    cfg = _config()
    asyncio.run(rg.write_report_introduction("q", "ctx", "role", cfg))
    asyncio.run(rg.write_conclusion("q", "ctx", "role", cfg))

    assert len(sent) == 2
    for prompt in sent:
        assert "IEEE" in prompt
        assert "APA" not in prompt
