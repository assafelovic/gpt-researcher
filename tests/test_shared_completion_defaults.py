"""MiniMax support must not change what other providers are sent. :-)"""
import pytest

from gpt_researcher.utils import llm


@pytest.fixture
def sent(monkeypatch):
    captured = {}

    class FakeProvider:
        last_response_metadata = last_usage_metadata = None

        async def get_chat_response(self, *args, **kwargs):
            return "ok"

    def get_llm(provider, **kwargs):
        captured.update(provider=provider, **kwargs)
        return FakeProvider()

    monkeypatch.delenv("LLM_KWARGS", raising=False)
    monkeypatch.setattr(llm, "get_llm", get_llm)
    return captured


@pytest.mark.parametrize("options,effort", [({}, "medium"), ({"reasoning_effort": "high"}, "high"),
                                            ({"llm_kwargs": {"reasoning_effort": "low"}}, "low")])
async def test_openai_reasoning_model_keeps_its_effort(sent, options, effort):
    await llm.create_chat_completion(
        [{"role": "user", "content": "hello"}], model="gpt-5.4", llm_provider="openai", **options,
    )
    assert sent["reasoning_effort"] == effort
    assert sent["max_tokens"] == 4000


@pytest.mark.parametrize("model", ["gpt-5.4", "MiniMax-M4"])
async def test_other_providers_keep_the_output_limit_guard(sent, model):
    messages = [{"role": "user", "content": "hello"}]
    await llm.create_chat_completion(messages, model=model, llm_provider="openai", max_tokens=200_000)
    assert sent["max_tokens"] == 200_000
    with pytest.raises(ValueError, match="200000"):
        await llm.create_chat_completion(messages, model=model, llm_provider="openai", max_tokens=200_001)
