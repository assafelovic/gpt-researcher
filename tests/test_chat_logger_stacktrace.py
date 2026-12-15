"""ChatLogger records the call stack, not the exception being handled."""

import asyncio
import json

from langchain_core.messages import AIMessage, AIMessageChunk

from gpt_researcher.llm_provider.generic.base import GenericLLMProvider


class _OfflineChat:
    async def ainvoke(self, messages, **kwargs):
        return AIMessage(content="OK")

    async def astream(self, messages, **kwargs):
        yield AIMessageChunk(content="OK")


async def _request_report(provider, stream, label):
    messages = [{"role": "user", "content": label}]
    assert await provider.get_chat_response(messages, stream=stream) == "OK"


async def _exercise(path, stream):
    provider = GenericLLMProvider(_OfflineChat(), chat_log=str(path), verbose=False)
    await _request_report(provider, stream, "normal")
    try:
        raise ValueError("unrelated local operation")
    except ValueError:
        await _request_report(provider, stream, "fallback")


def test_chat_log_records_call_stack(tmp_path):
    for stream in (False, True):
        path = tmp_path / f"chat-{stream}.jsonl"
        asyncio.run(_exercise(path, stream))
        entries = [json.loads(line) for line in path.read_text().splitlines()]
        assert len(entries) == 2
        for entry in entries:
            assert entry["response"] == "OK"
            assert "_request_report" in entry["stacktrace"]
            assert "NoneType: None" not in entry["stacktrace"]
            assert "unrelated local operation" not in entry["stacktrace"]
