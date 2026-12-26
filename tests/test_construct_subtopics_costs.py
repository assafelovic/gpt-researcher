"""Planning a detailed report's subtopics is a billed LLM call that must be counted."""

import pytest
from langchain_core.language_models.fake_chat_models import GenericFakeChatModel
from langchain_core.messages import AIMessage

import gpt_researcher.utils.llm as llm_module
from gpt_researcher import GPTResearcher
from gpt_researcher.config.variables.default import DEFAULT_CONFIG
from gpt_researcher.llm_provider import GenericLLMProvider


@pytest.mark.parametrize("content", ['{"subtopics": [{"task": "Battery chemistry"}]}', "not json"])
async def test_get_subtopics_adds_its_llm_cost(monkeypatch, content):
    deprecated = ["LLM_PROVIDER", "FAST_LLM_MODEL", "SMART_LLM_MODEL", "EMBEDDING_PROVIDER"]
    for key in [*DEFAULT_CONFIG, "CONFIG_PATH", *deprecated]:
        monkeypatch.delenv(key, raising=False)
    monkeypatch.setenv("SMART_LLM", "openai:gpt-6-sol")
    reply = AIMessage(
        content=content,
        usage_metadata={"input_tokens": 10_000, "output_tokens": 300, "total_tokens": 10_300},
    )
    provider = GenericLLMProvider(GenericFakeChatModel(messages=iter([reply])))
    monkeypatch.setattr(llm_module, "get_llm", lambda *args, **kwargs: provider)

    researcher = GPTResearcher(query="battery chemistries", verbose=False)
    await researcher.get_subtopics()

    # gpt-6-sol: $2 per million input tokens and $10 per million output tokens.
    assert researcher.get_costs() == pytest.approx(0.023)
