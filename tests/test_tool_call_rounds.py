"""A model may need several rounds of tool calls before it can answer."""

import json

import httpx
import pytest
from langchain_core.tools import tool

from gpt_researcher.utils.tools import MAX_TOOL_ROUNDS, create_chat_completion_with_tools


def _tool_calls(*topics):
    return {
        "role": "assistant", "content": None,
        "tool_calls": [{
            "id": f"call_{topic}", "type": "function",
            "function": {"name": "lookup", "arguments": json.dumps({"topic": topic})},
        } for topic in topics],
    }


async def _complete(monkeypatch, reply):
    """Run a completion whose nth HTTP response is ``reply(n, request)``."""
    monkeypatch.delenv("OPENAI_BASE_URL", raising=False)
    requests, lookups, costs = [], [], []

    @tool
    def lookup(topic: str) -> str:
        """Look up a research topic."""
        lookups.append(topic)
        return f"Notes about {topic}"

    async def respond(request):
        requests.append(json.loads(request.content))
        message = reply(len(requests), requests[-1])
        return httpx.Response(200, json={
            "id": "chatcmpl-offline", "object": "chat.completion", "created": 1,
            "model": "gpt-4o-mini",
            "choices": [{
                "index": 0, "message": message,
                "finish_reason": "tool_calls" if message.get("tool_calls") else "stop",
            }],
            "usage": {"prompt_tokens": 10, "completion_tokens": 5, "total_tokens": 15},
        })

    async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as http_client:
        answer, calls = await create_chat_completion_with_tools(
            messages=[{"role": "user", "content": "Compare Oslo and Bergen"}],
            tools=[lookup], model="gpt-4o-mini", llm_provider="openai",
            llm_kwargs={
                "api_key": "offline-test-key", "base_url": "https://offline.invalid/v1",
                "http_async_client": http_client, "use_responses_api": False,
            },
            cost_callback=costs.append,
        )
    return answer, calls, requests, lookups, costs


def _assert_every_tool_call_is_answered(request):
    asked = [c["id"] for m in request["messages"] for c in m.get("tool_calls") or []]
    answered = [m["tool_call_id"] for m in request["messages"] if m["role"] == "tool"]
    assert answered == asked


@pytest.mark.asyncio
async def test_follow_up_tool_calls_run_before_the_answer(monkeypatch):
    script = [
        _tool_calls("oslo"),
        _tool_calls("bergen", "norway"),
        {"role": "assistant", "content": "Oslo is larger."},
    ]
    answer, calls, requests, lookups, costs = await _complete(
        monkeypatch, lambda n, _: script[n - 1]
    )

    assert answer == "Oslo is larger."
    assert lookups == ["oslo", "bergen", "norway"]
    assert [call["args"]["topic"] for call in calls] == lookups
    assert len(costs) == len(requests) == 3
    _assert_every_tool_call_is_answered(requests[-1])
    assert requests[-1]["messages"][-1]["content"] == "Notes about norway"


@pytest.mark.asyncio
async def test_model_that_keeps_calling_tools_is_asked_to_answer(monkeypatch):
    def reply(n, request):
        if "limit reached" in str(request["messages"][-1]["content"]):
            return {"role": "assistant", "content": "Best answer so far."}
        return _tool_calls(f"topic{n}")

    answer, calls, requests, lookups, costs = await _complete(monkeypatch, reply)

    assert answer == "Best answer so far."
    assert len(lookups) == len(calls) == MAX_TOOL_ROUNDS
    assert len(costs) == len(requests) == MAX_TOOL_ROUNDS + 2
    _assert_every_tool_call_is_answered(requests[-1])


@pytest.mark.asyncio
async def test_model_that_ignores_the_limit_does_not_loop_forever(monkeypatch):
    _, _, requests, lookups, _ = await _complete(
        monkeypatch, lambda n, _: _tool_calls(f"topic{n}")
    )

    assert len(lookups) == MAX_TOOL_ROUNDS
    assert len(requests) == MAX_TOOL_ROUNDS + 2
