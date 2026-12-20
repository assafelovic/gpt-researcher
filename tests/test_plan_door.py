"""The plan door: Katailyst's model calls answered on the ChatGPT plans signed in on the server.

These pin what Katailyst relies on: a chat-completions body becomes a Codex Responses request the plan
accepts, an account that runs out hands the call to the next one, every failure is a status code
(so Katailyst can use its Gateway), and the answer comes back in the chat-completions shape.
"""
from __future__ import annotations

import base64
import importlib.util
import json
import time
from pathlib import Path
from types import SimpleNamespace

import httpx
import pytest

SERVICE_DIR = Path(__file__).resolve().parents[1] / "services" / "agent"


def _load():
    spec = importlib.util.spec_from_file_location("plan_door_under_test", SERVICE_DIR / "plan_door.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


door_module = _load()
PlanDoor = door_module.PlanDoor
PlanDoorError = door_module.PlanDoorError


def plain_input(messages):
    return [{"role": m["role"], "content": m.get("content")} for m in messages]


def jwt(exp):
    def part(data):
        return base64.urlsafe_b64encode(json.dumps(data).encode()).decode().rstrip("=")
    return f"{part({'alg': 'none'})}.{part({'exp': exp})}.sig"


class FakePool:
    """Hermes' credential pool, as much of it as the door uses (agent/credential_pool.py at 29112bef)."""

    def __init__(self, ids, *, refresh_ok=True):
        self._entries = [SimpleNamespace(id=i, runtime_api_key=f"token-{i}", access_token=None, last_status=None,
                                         last_error_reset_at=None) for i in ids]
        self.resting: list[tuple[str, int]] = []
        self.contexts: list[dict] = []
        self.refreshes: list[str] = []
        self.refresh_ok = refresh_ok

    def entries(self):
        return list(self._entries)

    def select(self):
        rested = {i for i, _ in self.resting}
        return next((e for e in self._entries if e.id not in rested), None)

    def mark_exhausted_and_rotate(self, *, status_code, credential_id, error_context=None, **_):
        self.resting.append((credential_id, status_code))
        self.contexts.append(error_context or {})
        entry = next((e for e in self._entries if e.id == credential_id), None)
        if entry is not None:
            entry.last_status = "exhausted"
            entry.last_error_reset_at = time.time() + 3600
        return self.select()

    def try_refresh_matching(self, *, credential_id, **_):
        self.refreshes.append(credential_id)
        entry = next(e for e in self._entries if e.id == credential_id)
        if not self.refresh_ok:
            return None
        entry.runtime_api_key = f"fresh-{credential_id}"
        return entry


def sse(*events):
    return "".join(f"data: {json.dumps(e)}\n\n" for e in events) + "data: [DONE]\n\n"


def finished(text="ready", *, output_on_completed=False, calls=()):
    items = []
    if text:
        items.append({"type": "message", "role": "assistant", "content": [{"type": "output_text", "text": text}]})
    for call in calls:
        items.append({"type": "function_call", "call_id": call[0], "name": call[1], "arguments": call[2]})
    response = {
        "id": "resp_1", "created_at": 1700000000, "status": "completed",
        "output": items if output_on_completed else None,
        "usage": {"input_tokens": 12, "output_tokens": 5, "total_tokens": 17,
                  "input_tokens_details": {"cached_tokens": 4}, "output_tokens_details": {"reasoning_tokens": 2}},
    }
    events = [] if output_on_completed else [{"type": "response.output_item.done", "item": item} for item in items]
    return sse(*events, {"type": "response.completed", "response": response})


def make_door(pool, handler, seen=None):
    def record(request: httpx.Request):
        if seen is not None:
            seen.append(request)
        return handler(request)

    return PlanDoor(
        pool_loader=lambda: pool,
        client_factory=lambda: httpx.Client(transport=httpx.MockTransport(record)),
        headers_for=lambda token: {"Authorization": f"Bearer {token}"},
        to_input=plain_input,
        clamp_effort=lambda effort, _slug: effort,
        clock=lambda: 0.0,
    )


BODY = {
    "model": "openai/gpt-5.6-sol",
    "messages": [
        {"role": "system", "content": "You are Julius."},
        {"role": "user", "content": "Say ready."},
    ],
}


def test_request_moves_system_text_to_instructions_and_drops_what_the_plan_refuses():
    request = door_module.responses_request(
        {
            **BODY,
            "temperature": 0.2,
            "max_tokens": 900,
            "top_p": 0.9,
            "reasoning_effort": "max",
            "tools": [{"type": "function", "function": {"name": "search", "description": "find", "parameters": {"type": "object"}}}],
            "tool_choice": {"type": "function", "function": {"name": "search"}},
            "response_format": {"type": "json_schema", "json_schema": {"name": "answer", "schema": {"type": "object"}, "strict": True}},
        },
        to_input=plain_input,
    )
    assert request["model"] == "gpt-5.6-sol"
    assert request["instructions"] == "You are Julius."
    assert request["input"] == [{"role": "user", "content": "Say ready."}]
    assert request["store"] is False and request["stream"] is True
    assert request["tools"] == [{"type": "function", "name": "search", "description": "find", "parameters": {"type": "object"}}]
    assert request["tool_choice"] == {"type": "function", "name": "search"}
    assert request["text"] == {"format": {"type": "json_schema", "name": "answer", "schema": {"type": "object"}, "strict": True}}
    # The effort is passed to Hermes' clamp as asked (gpt-5.6 takes ``max``), never narrowed first.
    assert request["reasoning"] == {"effort": "max"}
    for refused in ("temperature", "max_tokens", "max_output_tokens", "top_p"):
        assert refused not in request


def test_json_mode_names_json_in_the_input_when_the_caller_did_not():
    # The plan refuses JSON mode unless an input message says "json"; instructions do not count.
    request = door_module.responses_request(
        {**BODY, "response_format": {"type": "json_object"}}, to_input=plain_input
    )
    assert request["text"] == {"format": {"type": "json_object"}}
    assert request["instructions"] == "You are Julius."
    assert request["input"][0] == {"role": "user", "content": door_module.JSON_MODE_INSTRUCTION}
    assert "json" in " ".join(str(m.get("content")) for m in request["input"]).lower()
    # Saying it only in the system prompt is not enough for the plan.
    system_only = {**BODY, "messages": [{"role": "system", "content": "Reply in JSON."}, *BODY["messages"][1:]]}
    request = door_module.responses_request({**system_only, "response_format": {"type": "json_object"}}, to_input=plain_input)
    assert request["input"][0]["content"] == door_module.JSON_MODE_INSTRUCTION
    said = {**BODY, "messages": [*BODY["messages"][:-1], {"role": "user", "content": "Reply in JSON."}]}
    request = door_module.responses_request({**said, "response_format": {"type": "json_object"}}, to_input=plain_input)
    assert request["instructions"] == "You are Julius."
    assert all(m.get("content") != door_module.JSON_MODE_INSTRUCTION for m in request["input"])
    plain = door_module.responses_request(BODY, to_input=plain_input)
    assert plain["instructions"] == "You are Julius." and "text" not in plain


def test_a_failed_call_keeps_the_plans_reason():
    events = iter([{"type": "response.failed", "response": {"error": {"code": "invalid_request_error", "message": "Bad format."}}}])
    try:
        door_module.collect_response(events)
    except door_module.PlanDoorError as error:
        assert (error.status, error.kind, error.message) == (502, "invalid_request_error", "Bad format.")
    else:
        raise AssertionError("expected a refusal")


def test_a_model_that_is_not_openai_never_reaches_the_plan():
    seen = []
    door = make_door(FakePool(["a"]), lambda _r: httpx.Response(200, text=finished()), seen)
    with pytest.raises(PlanDoorError) as caught:
        door.complete({**BODY, "model": "anthropic/claude-opus-5.5"})
    assert caught.value.status == 404
    assert seen == []


def test_an_account_that_ran_out_hands_the_call_to_the_next_one():
    pool = FakePool(["first", "second"])
    seen = []

    def answer(request):
        if request.headers["Authorization"] == "Bearer token-first":
            return httpx.Response(429, json={"error": {"code": "usage_limit_reached"}})
        return httpx.Response(200, text=finished("ready"))

    completion = make_door(pool, answer, seen).complete(BODY)
    assert [r.headers["Authorization"] for r in seen] == ["Bearer token-first", "Bearer token-second"]
    assert pool.resting == [("first", 429)]
    assert completion["model"] == "openai/gpt-5.6-sol"
    assert completion["choices"][0]["message"] == {"role": "assistant", "content": "ready"}
    assert completion["choices"][0]["finish_reason"] == "stop"
    assert completion["usage"] == {
        "prompt_tokens": 12, "completion_tokens": 5, "total_tokens": 17,
        "prompt_tokens_details": {"cached_tokens": 4}, "completion_tokens_details": {"reasoning_tokens": 2},
    }
    assert completion["plan"] == {"served": True, "model": "openai/gpt-5.6-sol"}
    sent = json.loads(seen[-1].content)
    assert sent["model"] == "gpt-5.6-sol" and sent["instructions"] == "You are Julius."


def test_a_limit_reported_inside_the_stream_also_moves_to_the_next_account():
    pool = FakePool(["first", "second"])

    def answer(request):
        if request.headers["Authorization"] == "Bearer token-first":
            return httpx.Response(200, text=sse({"type": "response.failed", "response": {"error": {"code": "rate_limit_exceeded"}}}))
        return httpx.Response(200, text=finished("ready"))

    assert make_door(pool, answer).complete(BODY)["choices"][0]["message"]["content"] == "ready"
    assert pool.resting == [("first", 429)]


def test_when_every_plan_is_resting_the_answer_is_a_status_katailyst_falls_back_on():
    pool = FakePool(["a", "b", "c"])
    seen = []
    with pytest.raises(PlanDoorError) as caught:
        make_door(pool, lambda _r: httpx.Response(429, json={}), seen).complete(BODY)
    assert caught.value.status == 429 and caught.value.kind == "plans_busy"
    assert len(seen) == 3
    assert [status for _, status in pool.resting] == [429, 429, 429]


def test_a_stale_sign_in_is_refreshed_and_the_same_account_asked_again():
    pool = FakePool(["first", "second"])
    seen = []

    def answer(request):
        if request.headers["Authorization"] == "Bearer token-first":
            return httpx.Response(401, json={"error": {"code": "token_expired"}})
        return httpx.Response(200, text=finished("ready"))

    assert make_door(pool, answer, seen).complete(BODY)["choices"][0]["message"]["content"] == "ready"
    assert [r.headers["Authorization"] for r in seen] == ["Bearer token-first", "Bearer fresh-first"]
    assert pool.refreshes == ["first"] and pool.resting == []


def test_a_sign_in_that_cannot_be_refreshed_rests_and_the_next_account_answers():
    pool = FakePool(["first", "second"], refresh_ok=False)
    seen = []

    def answer(request):
        if request.headers["Authorization"] == "Bearer token-first":
            return httpx.Response(401, json={"error": {"code": "token_revoked"}})
        return httpx.Response(200, text=finished("ready"))

    make_door(pool, answer, seen).complete(BODY)
    assert pool.resting == [("first", 401)]
    assert len(seen) == 2


def test_a_sign_in_still_refused_after_its_refresh_is_asked_only_twice():
    pool = FakePool(["only"])
    seen = []
    with pytest.raises(PlanDoorError) as caught:
        make_door(pool, lambda _r: httpx.Response(401, json={"error": {"code": "token_expired"}}), seen).complete(BODY)
    assert caught.value.kind == "plans_busy"
    assert len(seen) == 2 and pool.refreshes == ["only"] and pool.resting == [("only", 401)]


def test_a_limit_rests_the_account_until_the_plan_says_it_resets():
    pool = FakePool(["first", "second"])

    def answer(request):
        if request.headers["Authorization"] == "Bearer token-first":
            return httpx.Response(429, json={"error": {"code": "usage_limit_reached", "message": "limit", "resets_in_seconds": 3600}})
        return httpx.Response(200, text=finished("ready"))

    before = time.time()
    make_door(pool, answer).complete(BODY)
    context = pool.contexts[0]
    assert context["reason"] == "usage_limit_reached" and context["message"] == "limit"
    assert before + 3590 < context["resets_at"] < time.time() + 3610


def test_an_edge_refusal_rests_no_account():
    pool = FakePool(["a", "b"])
    seen = []
    with pytest.raises(PlanDoorError) as caught:
        make_door(pool, lambda _r: httpx.Response(403, text="<html>Just a moment...</html>"), seen).complete(BODY)
    assert caught.value.status == 502
    assert pool.resting == [] and len(seen) == 1


def test_an_account_the_plan_refuses_by_name_rests_and_the_next_one_answers():
    pool = FakePool(["first", "second"])

    def answer(request):
        if request.headers["Authorization"] == "Bearer token-first":
            return httpx.Response(403, json={"detail": "This account is deactivated."})
        return httpx.Response(200, text=finished("ready"))

    assert make_door(pool, answer).complete(BODY)["choices"][0]["message"]["content"] == "ready"
    assert pool.resting == [("first", 403)]


def test_accounts_lists_each_plan_by_position_with_its_state():
    pool = FakePool(["a", "b", "c"])
    now = time.time()
    a, b, c = pool.entries()
    a.access_token = jwt(now + 10 * 3600)
    b.last_status, b.last_error_reset_at = "exhausted", now + 600
    c.last_status = "dead"
    listed = make_door(pool, lambda _r: httpx.Response(200)).accounts()
    assert listed["signedIn"] == 3 and listed["available"] == 1
    assert [item["state"] for item in listed["accounts"]] == ["ready", "resting", "signed_out"]
    assert 9.9 <= listed["accounts"][0]["signInExpiresInHours"] <= 10.0
    assert listed["accounts"][1]["signInExpiresInHours"] is None


def test_the_keeper_refreshes_only_sign_ins_that_run_out_soon():
    pool = FakePool(["soon", "later", "unknown", "gone"])
    now = time.time()
    soon, later, _unknown, gone = pool.entries()
    soon.access_token = jwt(now + 3600)
    later.access_token = jwt(now + 9 * 24 * 3600)
    gone.last_status = "dead"
    counts = make_door(pool, lambda _r: httpx.Response(200)).keep_signed_in()
    assert pool.refreshes == ["soon"]
    assert counts == {"checked": 4, "refreshed": 1, "failed": 1}


def test_a_model_the_plan_does_not_offer_is_a_404_not_a_rotation():
    pool = FakePool(["a", "b"])
    answer = lambda _r: httpx.Response(400, json={"detail": "The 'gpt-9' model is not supported when using Codex with a ChatGPT account."})
    with pytest.raises(PlanDoorError) as caught:
        make_door(pool, answer).complete({**BODY, "model": "openai/gpt-9"})
    assert caught.value.status == 404
    assert pool.resting == []


def test_tool_calls_come_back_as_chat_tool_calls():
    calls = [("call_abc", "search", '{"q":"icu"}')]
    completion = make_door(FakePool(["a"]), lambda _r: httpx.Response(200, text=finished("", calls=calls))).complete(BODY)
    choice = completion["choices"][0]
    assert choice["finish_reason"] == "tool_calls"
    assert choice["message"]["content"] is None
    assert choice["message"]["tool_calls"] == [{"id": "call_abc", "type": "function", "function": {"name": "search", "arguments": '{"q":"icu"}'}}]


def test_output_on_the_closing_event_is_used_when_no_item_events_came():
    completion = make_door(FakePool(["a"]), lambda _r: httpx.Response(200, text=finished("late", output_on_completed=True))).complete(BODY)
    assert completion["choices"][0]["message"]["content"] == "late"


def test_a_stream_that_ends_without_finishing_is_an_error_not_an_empty_answer():
    with pytest.raises(PlanDoorError) as caught:
        make_door(FakePool(["a"]), lambda _r: httpx.Response(200, text=sse({"type": "response.created"}))).complete(BODY)
    assert caught.value.status == 502


def test_a_stream_request_gets_chunks_with_usage_and_done():
    completion = door_module.chat_completion(
        {"id": "r", "created_at": 1, "status": "completed", "usage": {"input_tokens": 1, "output_tokens": 1},
         "output": [{"type": "message", "content": [{"type": "output_text", "text": "hi"}]}]},
        "openai/gpt-5.6-sol",
    )
    chunks = list(door_module.stream_chunks(completion))
    assert chunks[-1] == "data: [DONE]\n\n"
    first = json.loads(chunks[0][6:])
    last = json.loads(chunks[1][6:])
    assert first["choices"][0]["delta"] == {"role": "assistant", "content": "hi"}
    assert last["choices"][0]["finish_reason"] == "stop"
    assert last["usage"]["total_tokens"] == 2
    assert last["plan"]["served"] is True


def test_the_model_list_comes_from_the_plan_and_is_kept():
    seen = []
    door = make_door(FakePool(["a"]), lambda _r: httpx.Response(200, json={"models": [{"slug": "gpt-5.6-sol"}, {"slug": "gpt-5.6-luna"}]}), seen)
    assert door.models() == ["gpt-5.6-luna", "gpt-5.6-sol"]
    assert door.models() == ["gpt-5.6-luna", "gpt-5.6-sol"]
    assert len(seen) == 1


def test_mixed_tier_pool_unions_models_and_routes_frontier_calls_past_limited_accounts():
    pool = FakePool(["resting-pro", "plus", "pro"])
    pool.mark_exhausted_and_rotate(status_code=429, credential_id="resting-pro")
    seen = []

    def answer(request: httpx.Request):
        auth = request.headers["Authorization"]
        if request.method == "GET":
            if auth == "Bearer token-plus":
                return httpx.Response(200, json={"models": [{"slug": "gpt-6-luna"}, {"slug": "gpt-5.6-terra"}]})
            if auth == "Bearer token-pro":
                return httpx.Response(200, json={"models": [{"slug": "gpt-6.1-sol"}, {"slug": "gpt-6-astra"}, {"slug": "gpt-6-luna"}]})
            raise AssertionError(f"resting account should not be queried: {auth}")
        if auth == "Bearer token-plus":
            return httpx.Response(400, json={"detail": "The 'gpt-6.1-sol' model is not supported."})
        return httpx.Response(200, text=finished("answered by pro"))

    door = make_door(pool, answer, seen)
    assert door.models() == ["gpt-5.6-terra", "gpt-6-astra", "gpt-6-luna", "gpt-6.1-sol"]
    assert [r.headers["Authorization"] for r in seen] == ["Bearer token-plus", "Bearer token-pro"]

    # Cached per-account capability skips the limited account immediately for gpt-6.1-sol without resting it.
    seen.clear()
    result = door.complete({**BODY, "model": "openai/gpt-6.1-sol"})
    assert result["choices"][0]["message"]["content"] == "answered by pro"
    assert [r.headers["Authorization"] for r in seen] == ["Bearer token-pro"]
    assert pool.resting == [("resting-pro", 429)]


def test_complete_rotates_past_404_model_refusal_without_resting_account():
    pool = FakePool(["plus", "pro"])
    seen = []

    def answer(request: httpx.Request):
        if request.headers["Authorization"] == "Bearer token-plus":
            return httpx.Response(400, json={"detail": "The 'gpt-6.1-sol' model is not supported."})
        return httpx.Response(200, text=finished("from pro"))

    door = make_door(pool, answer, seen)
    result = door.complete({**BODY, "model": "openai/gpt-6.1-sol"})
    assert result["choices"][0]["message"]["content"] == "from pro"
    assert [r.headers["Authorization"] for r in seen] == ["Bearer token-plus", "Bearer token-pro"]
    # The limited account was NOT rested, so it can still answer models it supports.
    assert pool.resting == []


def test_models_survives_one_failing_account_and_refreshes_stale_401():
    pool = FakePool(["stale", "broken", "timeout", "html", "empty", "healthy"])
    seen = []

    def answer(request: httpx.Request):
        auth = request.headers["Authorization"]
        if auth == "Bearer token-stale":
            return httpx.Response(401, json={"error": {"code": "token_expired"}})
        if auth == "Bearer fresh-stale":
            return httpx.Response(200, json={"models": [{"slug": "gpt-6-astra"}]})
        if auth == "Bearer token-broken":
            return httpx.Response(502, text="bad gateway")
        if auth == "Bearer token-timeout":
            raise httpx.ReadTimeout("timed out")
        if auth == "Bearer token-html":
            return httpx.Response(200, text="<html>challenge</html>")
        if auth == "Bearer token-empty":
            return httpx.Response(200, json={"models": []})
        return httpx.Response(200, json={"models": [{"slug": "gpt-6.1-sol"}]})

    door = make_door(pool, answer, seen)
    assert door.models() == ["gpt-6-astra", "gpt-6.1-sol"]
    assert pool.refreshes == ["stale"]
    # An empty 200 never poisons account capability into skipping that account forever.
    assert door._known_models("empty") is None


def test_models_wraps_around_selected_and_skips_resting_accounts_after_selected():
    pool = FakePool(["early-pro", "plus", "resting-later"])
    pool.mark_exhausted_and_rotate(status_code=429, credential_id="resting-later")
    # Simulate non-index-0 select (e.g. round_robin or deferred refresh) selecting "plus" first.
    pool.select = lambda: pool.entries()[1]
    seen = []

    def answer(request: httpx.Request):
        auth = request.headers["Authorization"]
        if auth == "Bearer token-plus":
            return httpx.Response(200, json={"models": [{"slug": "gpt-6-luna"}]})
        if auth == "Bearer token-early-pro":
            return httpx.Response(200, json={"models": [{"slug": "gpt-6.1-sol"}]})
        raise AssertionError(f"resting account should not be queried: {auth}")

    door = make_door(pool, answer, seen)
    assert door.models() == ["gpt-6-luna", "gpt-6.1-sol"]
    assert [r.headers["Authorization"] for r in seen] == ["Bearer token-plus", "Bearer token-early-pro"]


def test_when_pro_accounts_are_429_and_plus_is_ready_frontier_returns_404_not_429():
    now = [0.0]
    pool = FakePool(["plus", "pro"])

    def answer(request: httpx.Request):
        auth = request.headers["Authorization"]
        if request.method == "GET":
            slugs = [{"slug": "gpt-6-luna"}] if auth == "Bearer token-plus" else [{"slug": "gpt-6.1-sol"}]
            return httpx.Response(200, json={"models": slugs})
        if auth == "Bearer token-pro":
            return httpx.Response(429, json={"error": {"code": "usage_limit_reached"}})
        return httpx.Response(200, text=finished("from plus"))

    door = PlanDoor(
        pool_loader=lambda: pool,
        client_factory=lambda: httpx.Client(transport=httpx.MockTransport(answer)),
        headers_for=lambda token: {"Authorization": f"Bearer {token}"},
        to_input=plain_input,
        clamp_effort=lambda effort, _slug: effort,
        clock=lambda: now[0],
    )
    assert door.models() == ["gpt-6-luna", "gpt-6.1-sol"]
    # Pro hits 429 while Plus is still ready for gpt-6-luna: return 404 (not 429) so Katailyst does not rest the whole door.
    with pytest.raises(PlanDoorError) as caught:
        door.complete({**BODY, "model": "openai/gpt-6.1-sol"})
    assert caught.value.status == 404
    assert pool.resting == [("pro", 429)]
    # Plus still serves gpt-6-luna immediately.
    assert door.complete({**BODY, "model": "openai/gpt-6-luna"})["choices"][0]["message"]["content"] == "from plus"
    # Per-account capability cache expires after MODELS_CACHE_SECONDS.
    now[0] = door_module.MODELS_CACHE_SECONDS + 1
    assert door._known_models("plus") is None


def test_dead_entry_after_terminal_refresh_is_not_overwritten_as_exhausted():
    pool = FakePool(["revoked", "healthy"])

    def terminal_refresh(*, credential_id, **_):
        entry = next(e for e in pool.entries() if e.id == credential_id)
        entry.last_status = "dead"
        return None

    pool.try_refresh_matching = terminal_refresh

    def answer(request: httpx.Request):
        if request.headers["Authorization"] == "Bearer token-revoked":
            return httpx.Response(401, json={"error": {"code": "token_expired"}})
        return httpx.Response(200, text=finished("from healthy"))

    assert make_door(pool, answer).complete(BODY)["choices"][0]["message"]["content"] == "from healthy"
    assert pool.resting == []
    assert pool.entries()[0].last_status == "dead"


fastapi = pytest.importorskip("fastapi")
testclient = pytest.importorskip("fastapi.testclient")


def _app(door, monkeypatch, token="door-secret"):
    if token is None:
        monkeypatch.delenv(door_module.TOKEN_ENV, raising=False)
    else:
        monkeypatch.setenv(door_module.TOKEN_ENV, token)
    app = fastapi.FastAPI()
    door_module.install(app, door, keeper=False)
    return testclient.TestClient(app)


def test_the_door_is_shut_without_its_key_and_to_a_wrong_key(monkeypatch):
    door = make_door(FakePool(["a"]), lambda _r: httpx.Response(200, text=finished()))
    assert _app(door, monkeypatch, token=None).post("/plan/v1/chat/completions", json=BODY).status_code == 503
    client = _app(door, monkeypatch)
    assert client.post("/plan/v1/chat/completions", json=BODY).status_code == 401
    assert client.post("/plan/v1/chat/completions", json=BODY, headers={"Authorization": "Bearer wrong"}).status_code == 401


def test_the_door_answers_plain_and_streamed_calls(monkeypatch):
    door = make_door(FakePool(["a"]), lambda _r: httpx.Response(200, text=finished("ready")))
    client = _app(door, monkeypatch)
    auth = {"Authorization": "Bearer door-secret"}
    plain = client.post("/plan/v1/chat/completions", json=BODY, headers=auth)
    assert plain.status_code == 200
    assert plain.json()["choices"][0]["message"]["content"] == "ready"
    streamed = client.post("/plan/v1/chat/completions", json={**BODY, "stream": True}, headers=auth)
    assert streamed.status_code == 200
    assert streamed.headers["content-type"].startswith("text/event-stream")
    assert streamed.text.endswith("data: [DONE]\n\n")
    accounts = client.get("/plan/v1/accounts", headers=auth).json()
    assert (accounts["signedIn"], accounts["available"]) == (1, 1)
    assert (accounts["callsRunning"], accounts["callCapacity"], accounts["lastFailure"]) == (0, door_module.CONCURRENT_CALLS, None)


@pytest.mark.parametrize("endpoint", ["chat/completions", "responses"])
@pytest.mark.parametrize("stream", [False, True])
def test_receipt_preserves_provider_evidence_separately_from_requested_policy(monkeypatch, endpoint, stream):
    reported = {"model": "gpt-6.2-sol-2026-12-01", "reasoning": {"effort": "medium"}}
    finished_event = {"type": "response.completed", "response": {"id": "resp_1", "status": "completed", **reported}}
    client = _app(make_door(FakePool(["a"]), lambda _: httpx.Response(200, text=sse(finished_event))), monkeypatch)
    body = {"messages": BODY["messages"]} if endpoint == "chat/completions" else {"input": "Say ready."}
    requested = "openai/gpt-6.2-astra"
    result = client.post(
        "/plan/v1/" + endpoint,
        json={**body, "model": requested, "reasoning_effort": "high", "stream": stream},
        headers={"Authorization": "Bearer door-secret"},
    )
    assert result.status_code == 200
    if stream:
        packets = [json.loads(line[6:]) for line in result.text.splitlines() if line.startswith("data: {")]
        answer = packets[-1] if endpoint == "chat/completions" else packets[-1]["response"]
    else:
        answer = result.json()
    assert answer["model"] == requested
    assert answer["plan"] == {
        "served": True, "model": requested,
        "providerModel": "gpt-6.2-sol-2026-12-01", "providerReasoningEffort": "medium",
    }


@pytest.mark.parametrize("metadata", [
    {}, {"model": ["wrong shape"], "reasoning": "high"},
    {"model": "not a model id", "reasoning": {"effort": ["high"]}},
])
def test_missing_provider_evidence_stays_absent(metadata):
    assert door_module.plan_receipt(metadata, BODY["model"]) == {"served": True, "model": BODY["model"]}


def test_accounts_reports_the_last_miss_by_kind_status_and_time_only(monkeypatch):
    door = make_door(FakePool(["a"]), lambda _r: httpx.Response(429, json={"error": {"message": "secret detail"}}))
    client = _app(door, monkeypatch)
    auth = {"Authorization": "Bearer door-secret"}
    assert client.post("/plan/v1/chat/completions", json=BODY, headers=auth).status_code == 429
    failure = client.get("/plan/v1/accounts", headers=auth).json()["lastFailure"]
    assert set(failure) == {"kind", "status", "at"}
    assert (failure["kind"], failure["status"]) == ("plans_busy", 429)
    assert failure["at"].endswith("Z")


def test_a_busy_plan_is_a_429_the_caller_can_fall_back_on(monkeypatch):
    door = make_door(FakePool(["a"]), lambda _r: httpx.Response(429, json={}))
    answer = _app(door, monkeypatch).post("/plan/v1/chat/completions", json=BODY, headers={"Authorization": "Bearer door-secret"})
    assert answer.status_code == 429
    assert answer.json()["error"]["type"] == "plans_busy"


def test_concurrent_calls_defaults_to_24_and_clamps_env_override():
    assert door_module.DEFAULT_CONCURRENT_CALLS == 24
    assert door_module.CONCURRENT_CALLS == 24
    assert door_module.resolve_concurrent_calls({}) == 24
    assert door_module.resolve_concurrent_calls({"PLAN_DOOR_CONCURRENT_CALLS": "32"}) == 32
    assert door_module.resolve_concurrent_calls({"PLAN_DOOR_CONCURRENT_CALLS": "1"}) == 4
    assert door_module.resolve_concurrent_calls({"PLAN_DOOR_CONCURRENT_CALLS": "-5"}) == 4
    assert door_module.resolve_concurrent_calls({"PLAN_DOOR_CONCURRENT_CALLS": "999"}) == 64
    assert door_module.resolve_concurrent_calls({"PLAN_DOOR_CONCURRENT_CALLS": "invalid"}) == 24


def test_install_concurrency_limiter_telemetry_and_models_pool_stay_consistent(monkeypatch):
    import threading

    import anyio

    monkeypatch.setenv("PLAN_DOOR_CONCURRENT_CALLS", "4")
    monkeypatch.setenv(door_module.TOKEN_ENV, "door-secret")
    entered = threading.Barrier(4, timeout=5.0)
    all_inside = threading.Event()
    release = threading.Event()
    pool = FakePool(["s1", "s2", "s3", "s4", "s5", "s6"])

    def answer(request: httpx.Request):
        if request.method == "GET":
            return httpx.Response(200, json={"models": [{"slug": "gpt-6.2-astra"}]})
        if entered.wait() == 0:
            all_inside.set()
        release.wait(timeout=5.0)
        return httpx.Response(200, text=finished("ok"))

    door = make_door(pool, answer)
    assert door.call_capacity() == 4

    # Verify models() ThreadPoolExecutor respects the same configured concurrency cap.
    seen_max_workers: list[int] = []
    real_executor = door_module.ThreadPoolExecutor

    def spy_executor(*args, **kwargs):
        seen_max_workers.append(kwargs.get("max_workers", args[0] if args else None))
        return real_executor(*args, **kwargs)

    monkeypatch.setattr(door_module, "ThreadPoolExecutor", spy_executor)
    assert door.models() == ["gpt-6.2-astra"]
    assert seen_max_workers == [4]

    app = fastapi.FastAPI()
    door_module.install(app, door, keeper=False)
    auth = {"Authorization": "Bearer door-secret"}
    astra_body = {**BODY, "model": "openai/gpt-6.2-astra"}

    async def exercise():
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://plan.test") as client:
            initial = (await client.get("/plan/v1/accounts", headers=auth)).json()
            assert (initial["callsRunning"], initial["callCapacity"]) == (0, 4)

            statuses: list[int] = []

            async def worker():
                res = await client.post("/plan/v1/chat/completions", json=astra_body, headers=auth)
                statuses.append(res.status_code)

            async with anyio.create_task_group() as tg:
                for _ in range(4):
                    tg.start_soon(worker)
                # Wait until all 4 worker threads are parked inside the CapacityLimiter(4).
                deadline = time.monotonic() + 5.0
                while not all_inside.is_set() and time.monotonic() < deadline:
                    await anyio.sleep(0.01)
                assert all_inside.is_set()

                busy = (await client.get("/plan/v1/accounts", headers=auth)).json()
                assert (busy["callsRunning"], busy["callCapacity"]) == (4, 4)

                # 5th concurrent request hits 503 door_full immediately (both chat and responses share the lane).
                overflow_chat = await client.post("/plan/v1/chat/completions", json=astra_body, headers=auth)
                assert overflow_chat.status_code == 503
                assert overflow_chat.json()["error"]["type"] == "door_full"

                overflow_resp = await client.post(
                    "/plan/v1/responses",
                    json={"model": "openai/gpt-6.2-astra", "input": "hi"},
                    headers=auth,
                )
                assert overflow_resp.status_code == 503
                assert overflow_resp.json()["error"]["type"] == "door_full"

                release.set()

            assert statuses == [200, 200, 200, 200]
            final = (await client.get("/plan/v1/accounts", headers=auth)).json()
            assert (final["callsRunning"], final["callCapacity"]) == (0, 4)
            assert final["lastFailure"]["kind"] == "door_full"

    anyio.run(exercise)


def test_default_capacity_handles_burst_above_legacy_limit_of_8(monkeypatch):
    import threading

    import anyio

    monkeypatch.delenv("PLAN_DOOR_CONCURRENT_CALLS", raising=False)
    monkeypatch.setenv(door_module.TOKEN_ENV, "door-secret")
    barrier = threading.Barrier(12, timeout=5.0)

    def answer(_request: httpx.Request):
        barrier.wait()
        return httpx.Response(200, text=finished("burst-ok"))

    door = make_door(FakePool(["a", "b", "c", "d", "e", "f"]), answer)
    app = fastapi.FastAPI()
    door_module.install(app, door, keeper=False)
    auth = {"Authorization": "Bearer door-secret"}

    async def exercise():
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://plan.test") as client:
            assert (await client.get("/plan/v1/accounts", headers=auth)).json()["callCapacity"] == 24
            statuses: list[int] = []

            async def worker():
                res = await client.post("/plan/v1/chat/completions", json=BODY, headers=auth)
                statuses.append(res.status_code)

            async with anyio.create_task_group() as tg:
                for _ in range(12):
                    tg.start_soon(worker)
            assert statuses == [200] * 12

    anyio.run(exercise)


def test_reasoning_effort_passthrough_and_clamping_for_gpt_6_2_astra(monkeypatch):
    import sys
    from types import ModuleType

    # Simulate Hermes' pinned agent.reasoning_effort only knowing legacy efforts for unknown models:
    # Plan Door must still preserve gpt-6.2-astra's low..max vocabulary instead of downgrading xhigh.
    fake_agent_pkg = ModuleType("agent")
    fake_reasoning = ModuleType("agent.reasoning_effort")
    fake_reasoning.codex_supported_efforts = lambda _slug: ("low", "medium", "high")
    fake_reasoning.clamp_effort = lambda effort, supported: effort if effort in supported else supported[-1]
    monkeypatch.setitem(sys.modules, "agent", fake_agent_pkg)
    monkeypatch.setitem(sys.modules, "agent.reasoning_effort", fake_reasoning)

    seen_bodies: list[dict] = []

    def answer(request: httpx.Request):
        seen_bodies.append(json.loads(request.content))
        return httpx.Response(200, text=finished("astra-ready"))

    door = PlanDoor(
        pool_loader=lambda: FakePool(["a"]),
        client_factory=lambda: httpx.Client(transport=httpx.MockTransport(answer)),
        headers_for=lambda token: {"Authorization": f"Bearer {token}"},
        to_input=plain_input,
        clock=lambda: 0.0,
    )
    client = _app(door, monkeypatch)
    auth = {"Authorization": "Bearer door-secret"}

    # 1) /plan/v1/chat/completions: top-level reasoning_effort for gpt-6.2-astra (low..max)
    for effort in ("low", "medium", "high", "xhigh", "max"):
        res = client.post(
            "/plan/v1/chat/completions",
            json={**BODY, "model": "openai/gpt-6.2-astra", "reasoning_effort": effort},
            headers=auth,
        )
        assert res.status_code == 200
        assert seen_bodies[-1]["model"] == "gpt-6.2-astra"
        assert seen_bodies[-1]["reasoning"] == {"effort": effort}

    # 2) /plan/v1/chat/completions: minimal/none clamp safely to Astra floor ("low"); nested reasoning.effort works
    for low_effort in ("none", "minimal"):
        res = client.post(
            "/plan/v1/chat/completions",
            json={**BODY, "model": "openai/gpt-6.2-astra", "reasoning_effort": low_effort},
            headers=auth,
        )
        assert res.status_code == 200
        assert seen_bodies[-1]["reasoning"] == {"effort": "low"}

    res = client.post(
        "/plan/v1/chat/completions",
        json={**BODY, "model": "openai/gpt-6.2-astra", "reasoning_effort": "  ", "reasoning": {"effort": "XHIGH"}},
        headers=auth,
    )
    assert res.status_code == 200
    assert seen_bodies[-1]["reasoning"] == {"effort": "xhigh"}

    # 3) Omitting reasoning_effort / reasoning or disabling leaves reasoning absent
    res = client.post(
        "/plan/v1/chat/completions",
        json={**BODY, "model": "openai/gpt-6.2-astra"},
        headers=auth,
    )
    assert res.status_code == 200
    assert "reasoning" not in seen_bodies[-1]

    res = client.post(
        "/plan/v1/chat/completions",
        json={**BODY, "model": "openai/gpt-6.2-astra", "reasoning": {"enabled": False, "effort": "high"}},
        headers=auth,
    )
    assert res.status_code == 200
    assert "reasoning" not in seen_bodies[-1]

    # 4) /plan/v1/responses: top-level reasoning_effort and nested reasoning.effort + omitted
    res = client.post(
        "/plan/v1/responses",
        json={"model": "openai/gpt-6.2-astra", "input": "Say ready.", "reasoning_effort": "xhigh"},
        headers=auth,
    )
    assert res.status_code == 200
    assert seen_bodies[-1]["model"] == "gpt-6.2-astra"
    assert seen_bodies[-1]["reasoning"] == {"effort": "xhigh"}
    assert res.json()["plan"] == {"served": True, "model": "openai/gpt-6.2-astra"}

    res = client.post(
        "/plan/v1/responses",
        json={"model": "openai/gpt-6.2-astra", "input": [{"role": "user", "content": "Hi"}], "reasoning": {"effort": "medium"}},
        headers=auth,
    )
    assert res.status_code == 200
    assert seen_bodies[-1]["reasoning"] == {"effort": "medium"}

    res = client.post(
        "/plan/v1/responses",
        json={"model": "openai/gpt-6.2-astra", "input": "No effort"},
        headers=auth,
    )
    assert res.status_code == 200
    assert "reasoning" not in seen_bodies[-1]

    # 5) Non-GPT-6 OpenAI reasoning model without Hermes falls back to DEFAULT_REASONING_EFFORTS (allows minimal)
    monkeypatch.delitem(sys.modules, "agent.reasoning_effort", raising=False)
    monkeypatch.delitem(sys.modules, "agent", raising=False)
    res = client.post(
        "/plan/v1/responses",
        json={"model": "openai/o3", "input": "Quick check", "reasoning_effort": "minimal"},
        headers=auth,
    )
    assert res.status_code == 200
    assert seen_bodies[-1]["model"] == "o3"
    assert seen_bodies[-1]["reasoning"] == {"effort": "minimal"}

    # 6) Invalid reasoning_effort / reasoning returns 400 without touching upstream
    before = len(seen_bodies)
    for endpoint, base_payload in (
        ("/plan/v1/chat/completions", {**BODY, "model": "openai/gpt-6.2-astra"}),
        ("/plan/v1/responses", {"model": "openai/gpt-6.2-astra", "input": "Hi"}),
    ):
        for bad in (
            {"reasoning_effort": "turbo"},
            {"reasoning_effort": 123},
            {"reasoning": {"effort": "bogus"}},
            {"reasoning": "not-an-object"},
        ):
            r = client.post(endpoint, json={**base_payload, **bad}, headers=auth)
            assert r.status_code == 400
            assert r.json()["error"]["type"] == "invalid_request"
    assert len(seen_bodies) == before


def test_responses_endpoint_handles_auth_streaming_instructions_and_refused_params(monkeypatch):
    seen_bodies: list[dict] = []

    def answer(request: httpx.Request):
        seen_bodies.append(json.loads(request.content))
        return httpx.Response(200, text=finished("resp-ready"))

    door = make_door(FakePool(["a"]), answer)
    assert _app(door, monkeypatch, token=None).post("/plan/v1/responses", json={"model": "openai/gpt-6.2-astra", "input": "hi"}).status_code == 503
    client = _app(door, monkeypatch)
    assert client.post("/plan/v1/responses", json={"model": "openai/gpt-6.2-astra", "input": "hi"}).status_code == 401

    auth = {"Authorization": "Bearer door-secret"}
    res = client.post(
        "/plan/v1/responses",
        json={
            "model": "openai/gpt-6.2-astra",
            "instructions": "Be brief.",
            "input": [
                {"role": "system", "content": "Extra rule."},
                {"role": "user", "content": "Ping"},
            ],
            "temperature": 0.4,
            "top_p": 0.9,
            "max_output_tokens": 500,
            "reasoning": {"effort": "high"},
        },
        headers=auth,
    )
    assert res.status_code == 200
    sent = seen_bodies[-1]
    assert sent["instructions"] == "Be brief.\n\nExtra rule."
    assert sent["input"] == [{"role": "user", "content": "Ping"}]
    assert sent["store"] is False and sent["stream"] is True
    assert sent["reasoning"] == {"effort": "high"}
    for refused in ("temperature", "top_p", "max_tokens", "max_output_tokens"):
        assert refused not in sent
    payload = res.json()
    assert payload["object"] == "response"
    assert payload["model"] == "openai/gpt-6.2-astra"
    assert payload["output"][0]["content"][0]["text"] == "resp-ready"

    streamed = client.post(
        "/plan/v1/responses",
        json={"model": "openai/gpt-6.2-astra", "input": "Stream it", "stream": True},
        headers=auth,
    )
    assert streamed.status_code == 200
    assert streamed.headers["content-type"].startswith("text/event-stream")
    assert "event: response.completed" in streamed.text
    assert streamed.text.endswith("data: [DONE]\n\n")


def test_first_token_timeout_env_default_and_clamping():
    assert door_module.DEFAULT_FIRST_TOKEN_TIMEOUT_SECONDS == 5.0
    assert door_module.FIRST_TOKEN_TIMEOUT_SECONDS == 5.0
    assert door_module.resolve_first_token_timeout({}) == 5.0
    assert door_module.resolve_first_token_timeout({"PLAN_DOOR_FIRST_TOKEN_TIMEOUT_S": "7.5"}) == 7.5
    assert door_module.resolve_first_token_timeout({"PLAN_DOOR_FIRST_TOKEN_TIMEOUT_S": "0.001"}) == 0.05
    assert door_module.resolve_first_token_timeout({"PLAN_DOOR_FIRST_TOKEN_TIMEOUT_S": "999"}) == 60.0
    for bad in ("0", "-2", "nan", "inf", "abc"):
        assert door_module.resolve_first_token_timeout({"PLAN_DOOR_FIRST_TOKEN_TIMEOUT_S": bad}) == 5.0


def test_stalled_seat_fails_over_cools_down_and_never_leaks_tokens(caplog):
    now = [100.0]
    pool = FakePool(["stalled-secret-seat", "healthy-seat"])
    seen: list[str] = []

    def answer(request: httpx.Request):
        auth = request.headers["Authorization"]
        seen.append(auth)
        if auth == "Bearer token-stalled-secret-seat":
            raise httpx.ReadTimeout("timed out reading headers")
        return httpx.Response(200, text=finished("from healthy"))

    door = PlanDoor(
        pool_loader=lambda: pool,
        client_factory=lambda: httpx.Client(transport=httpx.MockTransport(answer)),
        headers_for=lambda token: {"Authorization": f"Bearer {token}"},
        to_input=plain_input,
        clamp_effort=lambda effort, _slug: effort,
        clock=lambda: now[0],
        first_token_timeout_seconds=5.0,
        stall_cooldown_seconds=30.0,
    )

    with caplog.at_level("INFO", logger="plan_door"):
        result = door.complete(BODY)

    assert result["choices"][0]["message"]["content"] == "from healthy"
    assert seen == ["Bearer token-stalled-secret-seat", "Bearer token-healthy-seat"]
    # Transient stall must NOT permanently rest or kill the seat in Hermes' pool.
    assert pool.resting == []
    assert all(e.last_status is None for e in pool.entries())
    # Logs must never leak auth tokens or seat secrets.
    assert "token-stalled-secret-seat" not in caplog.text
    assert "Bearer " not in caplog.text

    # Accounts telemetry shows the stalled seat transiently degraded while cooldown is active.
    acct = door.accounts()
    assert (acct["signedIn"], acct["available"]) == (2, 1)
    assert [a["state"] for a in acct["accounts"]] == ["degraded", "ready"]

    # Immediate follow-up skips the degraded seat without waiting for another timeout.
    seen.clear()
    now[0] = 110.0
    assert door.complete(BODY)["choices"][0]["message"]["content"] == "from healthy"
    assert seen == ["Bearer token-healthy-seat"]

    # Once the short cooldown expires, seat 1 automatically becomes ready and eligible again.
    now[0] = 131.0
    assert [a["state"] for a in door.accounts()["accounts"]] == ["ready", "ready"]


def test_all_seats_stalling_returns_504_plan_timeout_without_leaking_tokens(monkeypatch, caplog):
    pool = FakePool(["seat-alpha", "seat-beta"])

    def always_stall(_request: httpx.Request):
        raise httpx.ConnectTimeout("connect timed out")

    door = PlanDoor(
        pool_loader=lambda: pool,
        client_factory=lambda: httpx.Client(transport=httpx.MockTransport(always_stall)),
        headers_for=lambda token: {"Authorization": f"Bearer {token}"},
        to_input=plain_input,
        clock=lambda: 0.0,
    )
    client = _app(door, monkeypatch)
    auth = {"Authorization": "Bearer door-secret"}
    with caplog.at_level("INFO", logger="plan_door"):
        resp = client.post("/plan/v1/chat/completions", json=BODY, headers=auth)
    assert resp.status_code == 504
    assert resp.json()["error"]["type"] == "plan_timeout"
    assert "token-seat-alpha" not in resp.text and "token-seat-beta" not in resp.text
    assert "token-seat-alpha" not in caplog.text and "token-seat-beta" not in caplog.text
    assert pool.resting == []
    failure = client.get("/plan/v1/accounts", headers=auth).json()["lastFailure"]
    assert (failure["kind"], failure["status"]) == ("plan_timeout", 504)


def test_keepalive_only_stream_past_first_token_deadline_fails_over():
    now = [0.0]
    pool = FakePool(["keepalive-stall", "healthy"])
    seen: list[str] = []

    class KeepaliveStream(httpx.SyncByteStream):
        def __iter__(self):
            yield b": keepalive\n\n"
            now[0] += 6.0
            yield b": still waiting\n\n"

    def answer(request: httpx.Request):
        auth = request.headers["Authorization"]
        seen.append(auth)
        if auth == "Bearer token-keepalive-stall":
            return httpx.Response(200, stream=KeepaliveStream())
        return httpx.Response(200, text=finished("healthy-after-keepalive"))

    door = PlanDoor(
        pool_loader=lambda: pool,
        client_factory=lambda: httpx.Client(transport=httpx.MockTransport(answer)),
        headers_for=lambda token: {"Authorization": f"Bearer {token}"},
        to_input=plain_input,
        clock=lambda: now[0],
        first_token_timeout_seconds=5.0,
    )
    result = door.complete(BODY)
    assert result["choices"][0]["message"]["content"] == "healthy-after-keepalive"
    assert seen == ["Bearer token-keepalive-stall", "Bearer token-healthy"]


def test_real_socket_first_token_timeout_failover_and_slow_thinking_survival(monkeypatch):
    import socket
    import threading

    monkeypatch.setenv("PLAN_DOOR_FIRST_TOKEN_TIMEOUT_S", "0.15")

    srv = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    srv.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    srv.bind(("127.0.0.1", 0))
    port = srv.getsockname()[1]
    srv.listen(8)
    stop = threading.Event()
    auths_seen: list[str] = []

    def serve():
        while not stop.is_set():
            srv.settimeout(0.1)
            try:
                conn, _ = srv.accept()
            except socket.timeout:
                continue

            def handle(sock: socket.socket):
                try:
                    raw = sock.recv(8192).decode("utf-8", "replace")
                    auth_line = next((line for line in raw.splitlines() if line.lower().startswith("authorization:")), "")
                    auths_seen.append(auth_line.split(":", 1)[1].strip() if ":" in auth_line else "")
                    if "token-hang-headers" in auth_line:
                        stop.wait(5.0)
                    elif "token-hang-body" in auth_line:
                        sock.sendall(
                            b"HTTP/1.1 200 OK\r\nContent-Type: text/event-stream\r\n"
                            b"Transfer-Encoding: chunked\r\nConnection: close\r\n\r\n"
                        )
                        stop.wait(5.0)
                    elif "token-slow-think" in auth_line:
                        sock.sendall(
                            b"HTTP/1.1 200 OK\r\nContent-Type: text/event-stream\r\n"
                            b"Transfer-Encoding: chunked\r\nConnection: close\r\n\r\n"
                        )
                        first_ev = b'data: {"type": "response.created"}\n\n'
                        sock.sendall(f"{len(first_ev):x}\r\n".encode() + first_ev + b"\r\n")
                        # Pause longer than first_token_timeout (0.15s) AFTER first event: must NOT time out.
                        time.sleep(0.32)
                        rest = finished("thought-deeply").encode("utf-8")
                        sock.sendall(f"{len(rest):x}\r\n".encode() + rest + b"\r\n0\r\n\r\n")
                    else:
                        body_bytes = finished("fast-healthy").encode("utf-8")
                        sock.sendall(
                            b"HTTP/1.1 200 OK\r\nContent-Type: text/event-stream\r\n"
                            + f"Content-Length: {len(body_bytes)}\r\nConnection: close\r\n\r\n".encode()
                            + body_bytes
                        )
                except OSError:
                    pass
                finally:
                    sock.close()

            threading.Thread(target=handle, args=(conn,), daemon=True).start()

    server_thread = threading.Thread(target=serve, daemon=True)
    server_thread.start()
    try:
        # 1) Hung headers seat -> fails over to hung body seat -> fails over to healthy seat in well under 2s.
        door = PlanDoor(
            pool_loader=lambda: FakePool(["hang-headers", "hang-body", "healthy"]),
            headers_for=lambda token: {"Authorization": f"Bearer {token}", "Content-Type": "application/json"},
            to_input=plain_input,
            base_url=f"http://127.0.0.1:{port}",
            stall_cooldown_seconds=30.0,
        )
        t0 = time.monotonic()
        res = door.complete({**BODY, "model": "openai/gpt-6.2-astra", "reasoning_effort": "high"})
        elapsed = time.monotonic() - t0
        assert res["choices"][0]["message"]["content"] == "fast-healthy"
        assert elapsed < 2.0
        assert auths_seen == ["Bearer token-hang-headers", "Bearer token-hang-body", "Bearer token-healthy"]

        # 2) Slow-thinking seat: emits first SSE event fast, then pauses > first_token_timeout before completing.
        auths_seen.clear()
        think_door = PlanDoor(
            pool_loader=lambda: FakePool(["slow-think", "unused-backup"]),
            headers_for=lambda token: {"Authorization": f"Bearer {token}", "Content-Type": "application/json"},
            to_input=plain_input,
            base_url=f"http://127.0.0.1:{port}",
        )
        res2 = think_door.complete({**BODY, "model": "openai/gpt-6.2-astra", "reasoning_effort": "xhigh"})
        assert res2["choices"][0]["message"]["content"] == "thought-deeply"
        assert auths_seen == ["Bearer token-slow-think"]
    finally:
        stop.set()
        srv.close()
        server_thread.join(timeout=2.0)


def test_simultaneous_burst_above_capacity_fails_fast_with_503_without_queuing(monkeypatch):
    import threading

    import anyio

    monkeypatch.setenv("PLAN_DOOR_CONCURRENT_CALLS", "4")
    monkeypatch.setenv(door_module.TOKEN_ENV, "door-secret")
    entered = threading.Barrier(4, timeout=5.0)
    release = threading.Event()

    def answer(_request: httpx.Request):
        entered.wait()
        release.wait(timeout=5.0)
        return httpx.Response(200, text=finished("admitted"))

    door = make_door(FakePool(["a", "b", "c", "d"]), answer)
    app = fastapi.FastAPI()
    door_module.install(app, door, keeper=False)
    auth = {"Authorization": "Bearer door-secret"}

    async def exercise():
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://plan.test") as client:
            statuses: list[int] = []
            errors: list[str] = []

            async def worker(endpoint):
                res = await client.post(endpoint, json=BODY, headers=auth)
                statuses.append(res.status_code)
                if res.status_code != 200:
                    errors.append(res.json()["error"]["type"])

            async with anyio.create_task_group() as tg:
                # Fire 8 simultaneous requests before any thread acquires the worker pool:
                # exactly 4 must be admitted and 4 must fail fast with 503 door_full.
                for endpoint in ("/plan/v1/chat/completions", "/plan/v1/chat/completions/single-attempt") * 4:
                    tg.start_soon(worker, endpoint)
                deadline = time.monotonic() + 5.0
                while len(errors) < 4 and time.monotonic() < deadline:
                    await anyio.sleep(0.01)
                assert errors == ["door_full"] * 4
                release.set()

            assert sorted(statuses) == [200, 200, 200, 200, 503, 503, 503, 503]
            final = (await client.get("/plan/v1/accounts", headers=auth)).json()
            assert (final["callsRunning"], final["callCapacity"]) == (0, 4)

    anyio.run(exercise)


def test_degraded_lower_tier_seat_does_not_mask_unsupported_model_as_timeout():
    now = [10.0]
    pool = FakePool(["plus", "pro"])
    stall_plus = [True]

    def answer(request: httpx.Request):
        auth = request.headers["Authorization"]
        if request.method == "GET":
            slugs = [{"slug": "gpt-6-luna"}] if auth == "Bearer token-plus" else [{"slug": "gpt-6.2-astra"}]
            return httpx.Response(200, json={"models": slugs})
        if auth == "Bearer token-plus" and stall_plus[0]:
            raise httpx.ReadTimeout("stalled")
        return httpx.Response(200, text=finished("ok"))

    door = PlanDoor(
        pool_loader=lambda: pool,
        client_factory=lambda: httpx.Client(transport=httpx.MockTransport(answer)),
        headers_for=lambda token: {"Authorization": f"Bearer {token}"},
        to_input=plain_input,
        clock=lambda: now[0],
        stall_cooldown_seconds=30.0,
    )
    assert door.models() == ["gpt-6-luna", "gpt-6.2-astra"]

    # Degrade the Plus seat on a model it actually offers.
    with pytest.raises(PlanDoorError) as stalled_err:
        door.complete({**BODY, "model": "openai/gpt-6-luna"})
    assert stalled_err.value.status == 504

    # Asking for a model neither seat offers (or one only Pro offers while Pro rests) must still
    # return 404 model_not_on_plan rather than blaming Plus's unrelated transient degradation.
    with pytest.raises(PlanDoorError) as unsupported_err:
        door.complete({**BODY, "model": "openai/gpt-99"})
    assert unsupported_err.value.status == 404
    assert unsupported_err.value.kind == "model_not_on_plan"


def test_responses_stream_chunks_emits_valid_openai_responses_sse_lifecycle():
    from services.agent.plan_door import responses_stream_chunks

    sample = {
        "id": "resp_123",
        "object": "response",
        "created_at": 1700000000,
        "status": "completed",
        "model": "gpt-6.2-astra",
        "output": [
            {
                "id": "msg_1",
                "type": "message",
                "role": "assistant",
                "status": "completed",
                "content": [{"type": "output_text", "text": "Hello nurse!", "annotations": []}],
            },
            {
                "id": "fc_1",
                "type": "function_call",
                "call_id": "call_1",
                "name": "lookup_hospital",
                "arguments": '{"name":"MercyOne"}',
                "status": "completed",
            },
        ],
        "usage": {"input_tokens": 5, "output_tokens": 4, "total_tokens": 9},
    }

    chunks = list(responses_stream_chunks(sample))
    assert chunks[-1] == "data: [DONE]\n\n"

    events = []
    for chunk in chunks[:-1]:
        data_lines = [line[6:] for line in chunk.splitlines() if line.startswith("data: ")]
        assert len(data_lines) == 1
        events.append(json.loads(data_lines[0]))

    types = [e["type"] for e in events]
    assert types == [
        "response.created",
        "response.output_item.added",
        "response.content_part.added",
        "response.output_text.delta",
        "response.output_text.done",
        "response.content_part.done",
        "response.output_item.done",
        "response.output_item.added",
        "response.function_call_arguments.delta",
        "response.function_call_arguments.done",
        "response.output_item.done",
        "response.completed",
    ]
    assert [e["sequence_number"] for e in events] == list(range(len(events)))
    text_delta = next(e for e in events if e["type"] == "response.output_text.delta")
    assert text_delta["delta"] == "Hello nurse!"
    assert text_delta["output_index"] == 0
    assert text_delta["content_index"] == 0
    assert text_delta["item_id"] == "msg_1"
    fn_delta = next(e for e in events if e["type"] == "response.function_call_arguments.delta")
    assert fn_delta["delta"] == '{"name":"MercyOne"}'
    assert fn_delta["output_index"] == 1
    assert fn_delta["item_id"] == "fc_1"


def test_first_token_stream_start_tls_closes_socket_on_expired_deadline():
    import httpcore
    from services.agent.plan_door import _FirstTokenBackend, _FirstTokenStream

    class DummyStream(httpcore.NetworkStream):
        def __init__(self):
            self.closed = False

        def read(self, max_bytes: int, timeout: float | None = None) -> bytes:
            return b""

        def write(self, buffer: bytes, timeout: float | None = None) -> None:
            return None

        def close(self) -> None:
            self.closed = True

        def start_tls(self, ssl_context, server_hostname=None, timeout=None):
            raise AssertionError("start_tls should not run after deadline expired")

    now = [100.0]
    backend = _FirstTokenBackend(clock=lambda: now[0])
    backend.arm(100.0)  # already expired
    inner = DummyStream()
    wrapped = _FirstTokenStream(inner, backend)

    with pytest.raises(httpcore.ConnectTimeout):
        wrapped.start_tls(ssl_context=None, server_hostname="example.com", timeout=5.0)
    assert inner.closed is True


def test_distinct_inventory_prefers_working_copy_and_never_leaks_identity(monkeypatch):
    now = 1_800_000_000
    monkeypatch.setattr(door_module.time, "time", lambda: now)
    pool = FakePool(list("abcdefghi"))
    rows = pool.entries()
    for entry, identity in zip(rows, ["one-private", "one-private", "two-private", "two-private",
                                      "three-private", "four-private", "five-private", "six-private", None]):
        claims = {"exp": now + 3600, "https://api.openai.com/auth": {"chatgpt_account_id": identity}}
        payload = base64.urlsafe_b64encode(json.dumps(claims).encode()).decode().strip("=")
        entry.access_token = f"header.{payload}.private"
    rows[0].last_status = rows[5].last_status = "dead"
    for index, reset in [(2, now + 60.25), (3, now + 60), (4, None), (6, now - 30)]:
        rows[index].last_status = "exhausted"
        rows[index].last_error_reset_at = reset
    door = make_door(pool, lambda _r: pytest.fail("status must not call a model"))
    door._mark_seat_degraded(rows[7].id)
    report = door.accounts()
    assert report["signedIn"] == 9  # legacy row count
    assert report["inventory"] == {
        "signedIn": 5, "ready": 2, "resting": 2, "degraded": 1, "signedOut": 1,
        "duplicateEntries": 2, "unidentifiedEntries": 1, "resetsAt": ["2027-01-15T08:01:00.000000Z"],
    }
    assert report["accounts"][2]["resetAt"] == "2027-01-15T08:01:00.250000Z"
    assert report["accounts"][4]["resetAt"] is None
    assert report["accounts"][6]["resetAt"] is None
    assert "private" not in json.dumps(report)
    assert rows[0].access_token not in json.dumps(report)


def test_inventory_cannot_turn_unknown_or_expired_sign_ins_into_six_subscriptions():
    pool = FakePool(list("abcdef"))
    for entry in pool.entries():
        entry.access_token = "malformed"
    rows = pool.entries()
    rows[0].last_status, rows[0].last_error_reset_at = "exhausted", float("inf")
    result = make_door(pool, lambda _r: pytest.fail("unexpected call")).accounts()
    assert result["inventory"]["unidentifiedEntries"] == 6
    assert result["inventory"]["signedIn"] == 0
    assert result["inventory"]["resetsAt"] == []


def test_max_inflight_per_seat_env_default_and_clamping():
    assert door_module.DEFAULT_MAX_INFLIGHT_PER_SEAT == 3
    assert door_module.resolve_max_inflight_per_seat({}) == 3
    assert door_module.resolve_max_inflight_per_seat({"PLAN_DOOR_MAX_INFLIGHT_PER_SEAT": "5"}) == 5
    assert door_module.resolve_max_inflight_per_seat({"PLAN_DOOR_MAX_INFLIGHT_PER_SEAT": "0"}) == 1
    assert door_module.resolve_max_inflight_per_seat({"PLAN_DOOR_MAX_INFLIGHT_PER_SEAT": "99"}) == 16
    assert door_module.resolve_max_inflight_per_seat({"PLAN_DOOR_MAX_INFLIGHT_PER_SEAT": "bad"}) == 3


def test_concurrent_burst_spreads_across_ready_seats_and_releases_inflight():
    import concurrent.futures
    import threading

    pool = FakePool(["seat-1", "seat-2", "seat-3"])
    gate = threading.Event()
    started = threading.Barrier(6)
    seen_lock = threading.Lock()
    seen_tokens: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        with seen_lock:
            seen_tokens.append(request.headers["Authorization"])
        started.wait(timeout=5.0)
        gate.wait(timeout=5.0)
        return httpx.Response(200, text=finished("ok"))

    door = PlanDoor(
        pool_loader=lambda: pool,
        client_factory=lambda: httpx.Client(transport=httpx.MockTransport(handler)),
        headers_for=lambda token: {"Authorization": f"Bearer {token}"},
        to_input=plain_input,
        clamp_effort=lambda effort, _slug: effort,
        clock=lambda: 0.0,
        max_inflight_per_seat=2,
    )

    body = {"model": "openai/gpt-6.3-astra", "messages": [{"role": "user", "content": "hi"}]}
    with concurrent.futures.ThreadPoolExecutor(max_workers=6) as executor:
        futures = [executor.submit(door.complete, body) for _ in range(6)]
        # Wait until all 6 calls are simultaneously in flight across the 3 seats (2 each).
        deadline = time.monotonic() + 5.0
        while time.monotonic() < deadline:
            snap = door.accounts()
            if sum(row["inFlight"] for row in snap["accounts"]) == 6:
                break
            time.sleep(0.01)
        mid = door.accounts()
        assert mid["maxInFlightPerSeat"] == 2
        assert [row["inFlight"] for row in mid["accounts"]] == [2, 2, 2]
        gate.set()
        for future in futures:
            assert future.result()["choices"][0]["message"]["content"] == "ok"

    assert sorted(seen_tokens) == [
        "Bearer token-seat-1",
        "Bearer token-seat-1",
        "Bearer token-seat-2",
        "Bearer token-seat-2",
        "Bearer token-seat-3",
        "Bearer token-seat-3",
    ]
    after = door.accounts()
    assert [row["inFlight"] for row in after["accounts"]] == [0, 0, 0]


def test_overflow_above_soft_cap_picks_least_loaded_seat_and_releases_on_error():
    import concurrent.futures
    import threading

    pool = FakePool(["seat-1", "seat-2"])
    gate = threading.Event()
    entered = threading.Barrier(3)
    seen_lock = threading.Lock()
    seen_tokens: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        with seen_lock:
            seen_tokens.append(request.headers["Authorization"])
        entered.wait(timeout=5.0)
        gate.wait(timeout=5.0)
        return httpx.Response(500, text="boom")

    door = PlanDoor(
        pool_loader=lambda: pool,
        client_factory=lambda: httpx.Client(transport=httpx.MockTransport(handler)),
        headers_for=lambda token: {"Authorization": f"Bearer {token}"},
        to_input=plain_input,
        clamp_effort=lambda effort, _slug: effort,
        clock=lambda: 0.0,
        max_inflight_per_seat=1,
    )

    body = {"model": "openai/gpt-6.3-astra", "messages": [{"role": "user", "content": "hi"}]}
    with concurrent.futures.ThreadPoolExecutor(max_workers=3) as executor:
        futures = [executor.submit(door.complete, body) for _ in range(3)]
        deadline = time.monotonic() + 5.0
        while time.monotonic() < deadline:
            snap = door.accounts()
            if sum(row["inFlight"] for row in snap["accounts"]) == 3:
                break
            time.sleep(0.01)
        mid = door.accounts()
        assert sorted(row["inFlight"] for row in mid["accounts"]) == [1, 2]
        gate.set()
        for future in futures:
            with pytest.raises(door_module.PlanDoorError):
                future.result()

    assert [row["inFlight"] for row in door.accounts()["accounts"]] == [0, 0]


def test_sticky_prefix_affinity_routes_same_long_prompt_to_same_seat_and_overflows_cleanly():
    pool = FakePool(["seat-1", "seat-2", "seat-3", "seat-4"])
    seen_tokens: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen_tokens.append(request.headers["Authorization"])
        return httpx.Response(200, text=finished("ok"))

    door = PlanDoor(
        pool_loader=lambda: pool,
        client_factory=lambda: httpx.Client(transport=httpx.MockTransport(handler)),
        headers_for=lambda token: {"Authorization": f"Bearer {token}"},
        to_input=plain_input,
        clamp_effort=lambda effort, _slug: effort,
        clock=lambda: 0.0,
        max_inflight_per_seat=2,
    )

    long_prefix = "You are Victoria, HLT operations lead. " + ("Context block detail. " * 40)
    body_a = {
        "model": "openai/gpt-6.3-astra",
        "messages": [
            {"role": "system", "content": long_prefix},
            {"role": "user", "content": "Check fleet health."},
        ],
    }
    body_explicit = {
        "model": "openai/gpt-6.3-astra",
        "prompt_cache_key": "briefing:static:sha256:abc123",
        "messages": [{"role": "user", "content": "Draft note."}],
    }

    for _ in range(3):
        assert door.complete(body_a)["choices"][0]["message"]["content"] == "ok"
    assert len(set(seen_tokens)) == 1

    seen_tokens.clear()
    for _ in range(3):
        assert door.complete(body_explicit)["choices"][0]["message"]["content"] == "ok"
    assert len(set(seen_tokens)) == 1

    # Explicit prompt_cache_key selects a deterministic slot and falls over cleanly when that seat is at cap.
    sticky_token = seen_tokens[0]
    sticky_id = sticky_token.replace("Bearer token-", "")
    door._acquire_seat(sticky_id)
    door._acquire_seat(sticky_id)
    seen_tokens.clear()
    assert door.complete(body_explicit)["choices"][0]["message"]["content"] == "ok"
    assert seen_tokens[0] != sticky_token
    door._release_seat(sticky_id)
    door._release_seat(sticky_id)
