"""The plan door: OpenAI chat calls answered on the ChatGPT plans signed in here.

Owner, 15 Nov 2026 ("All agents, through one plan door"): every Katailyst agent tries Alec's ChatGPT
plans first, then the Vercel AI Gateway, then OpenRouter. Katailyst asks this door for a model call in
the OpenAI chat-completions shape it already speaks. The door asks the Codex Responses endpoint
(chatgpt.com/backend-api/codex) with one of the plan sign-ins Hermes keeps in its credential pool,
and answers in the chat-completions shape. When an account runs out it is marked and the next one is
asked, so the plans are used one after another (the pool's fill-first order), as Alec uses them.

Any answer other than 200 tells Katailyst to use its Gateway for that call. The door never spends
money: a plan sign-in is capped at the plan's price while the account's credit switches stay off.

What it does not do: hold a conversation, run tools or keep anything. It answers one model call, and
the message text never reaches a log. A stream request is answered when the plan has finished, as one
stream of chunks, so a failure is always a status code Katailyst can fall back on, never a cut stream.
"""

import hashlib
import hmac
import json
import logging
import math
import os
import threading
import time
from collections.abc import Callable, Iterator, Mapping
from concurrent.futures import ThreadPoolExecutor
from typing import Any

import httpcore
import httpx

try:
    from plan_door_receipt import PlanDoorError, chat_completion, collect_response, plan_receipt, private_failure, stream_chunks
except ModuleNotFoundError as exc:
    if exc.name != "plan_door_receipt":
        raise
    from services.agent.plan_door_receipt import PlanDoorError, chat_completion, collect_response, plan_receipt, private_failure, stream_chunks

try:
    from plan_door_inventory import account_inventory, reset_at
    from plan_door_auth_store import decode_jwt_claims
except ModuleNotFoundError as exc:
    if exc.name != "plan_door_inventory":
        raise
    from services.agent.plan_door_inventory import account_inventory, reset_at
    from services.agent.plan_door_auth_store import decode_jwt_claims

logger = logging.getLogger("plan_door")

TOKEN_ENV = "HLT_PLAN_DOOR_TOKEN"
CODEX_BASE_URL = "https://chatgpt.com/backend-api/codex"
PROVIDER = "openai-codex"
# Katailyst names OpenAI models the Gateway way; the plan knows the bare slug.
MODEL_PREFIX = "openai/"
DEFAULT_INSTRUCTIONS = "You are a helpful assistant."
JSON_MODE_INSTRUCTION = "Answer with one JSON object and nothing else."
CALL_TIMEOUT_SECONDS = 300.0
MODELS_CACHE_SECONDS = 600.0
# Tight per-account budget so a multi-account union finishes well inside Katailyst's 3s /models read timeout.
MODELS_ACCOUNT_TIMEOUT = httpx.Timeout(2.0, connect=1.5)
# Plan calls in flight at once. Each holds a worker thread for up to minutes, so they get their own
# lane and never queue the server's health check behind them; a call beyond it goes to the Gateway.
CONCURRENT_CALLS_ENV = "PLAN_DOOR_CONCURRENT_CALLS"
DEFAULT_CONCURRENT_CALLS = 24
MIN_CONCURRENT_CALLS = 4
MAX_CONCURRENT_CALLS = 64
# Soft per-seat concurrency cap: drains seat #1 fill-first up to this many calls, then overflows
# across other ready seats instead of piling 24 calls onto one seat into a first-token stall.
MAX_INFLIGHT_PER_SEAT_ENV = "PLAN_DOOR_MAX_INFLIGHT_PER_SEAT"
DEFAULT_MAX_INFLIGHT_PER_SEAT = 3
MIN_MAX_INFLIGHT_PER_SEAT = 1
MAX_MAX_INFLIGHT_PER_SEAT = 16
# How long a seat may stall before returning headers / its first SSE event before failing over.
FIRST_TOKEN_TIMEOUT_ENV = "PLAN_DOOR_FIRST_TOKEN_TIMEOUT_S"
DEFAULT_FIRST_TOKEN_TIMEOUT_SECONDS = 5.0
MIN_FIRST_TOKEN_TIMEOUT_SECONDS = 0.05
MAX_FIRST_TOKEN_TIMEOUT_SECONDS = 60.0
# Short in-memory cooldown for a seat that stalled before headers / first token (not a 1-hour rest).
STALL_COOLDOWN_SECONDS = 30.0
# Allowed incoming reasoning effort levels ordered lowest -> highest for model-safe clamping.
REASONING_EFFORT_ORDER: tuple[str, ...] = (
    "none",
    "minimal",
    "low",
    "medium",
    "high",
    "xhigh",
    "max",
)
ALLOWED_REASONING_EFFORTS: frozenset[str] = frozenset(REASONING_EFFORT_ORDER)
# GPT-6.x / Astra reasoning models (including gpt-6.2-astra and gpt-6.2-sol) accept low..max on Codex.
GPT6_REASONING_EFFORTS: tuple[str, ...] = ("low", "medium", "high", "xhigh", "max")
DEFAULT_REASONING_EFFORTS: tuple[str, ...] = ("minimal", "low", "medium", "high", "xhigh", "max")
# A limit or an exhausted plan rests that account and the next one is asked.
REST_STATUSES = frozenset({402, 429})
# A sign-in whose access token runs out within this long is refreshed by the keeper (``keep_signed_in``).
REFRESH_AHEAD_SECONDS = 3 * 24 * 60 * 60


def resolve_concurrent_calls(env: Mapping[str, str] | None = None) -> int:
    """Resolve max concurrent plan calls from ``PLAN_DOOR_CONCURRENT_CALLS`` (default 24, clamped 4..64)."""
    raw = ((env if env is not None else os.environ).get(CONCURRENT_CALLS_ENV) or "").strip()
    if not raw:
        return DEFAULT_CONCURRENT_CALLS
    try:
        parsed = int(raw)
    except ValueError:
        logger.warning(
            "plan door: ignoring invalid %s; using default %d",
            CONCURRENT_CALLS_ENV,
            DEFAULT_CONCURRENT_CALLS,
        )
        return DEFAULT_CONCURRENT_CALLS
    return max(MIN_CONCURRENT_CALLS, min(MAX_CONCURRENT_CALLS, parsed))


def resolve_max_inflight_per_seat(env: Mapping[str, str] | None = None) -> int:
    """Resolve soft per-seat concurrency cap from ``PLAN_DOOR_MAX_INFLIGHT_PER_SEAT`` (default 3, clamped 1..16)."""
    raw = ((env if env is not None else os.environ).get(MAX_INFLIGHT_PER_SEAT_ENV) or "").strip()
    if not raw:
        return DEFAULT_MAX_INFLIGHT_PER_SEAT
    try:
        parsed = int(raw)
    except ValueError:
        logger.warning(
            "plan door: ignoring invalid %s; using default %d",
            MAX_INFLIGHT_PER_SEAT_ENV,
            DEFAULT_MAX_INFLIGHT_PER_SEAT,
        )
        return DEFAULT_MAX_INFLIGHT_PER_SEAT
    return max(MIN_MAX_INFLIGHT_PER_SEAT, min(MAX_MAX_INFLIGHT_PER_SEAT, parsed))


def resolve_first_token_timeout(env: Mapping[str, str] | None = None) -> float:
    """Resolve first-token failover timeout from ``PLAN_DOOR_FIRST_TOKEN_TIMEOUT_S`` (default 5.0s)."""
    raw = ((env if env is not None else os.environ).get(FIRST_TOKEN_TIMEOUT_ENV) or "").strip()
    if not raw:
        return DEFAULT_FIRST_TOKEN_TIMEOUT_SECONDS
    try:
        parsed = float(raw)
    except ValueError:
        logger.warning(
            "plan door: ignoring invalid %s; using default %.1fs",
            FIRST_TOKEN_TIMEOUT_ENV,
            DEFAULT_FIRST_TOKEN_TIMEOUT_SECONDS,
        )
        return DEFAULT_FIRST_TOKEN_TIMEOUT_SECONDS
    if not math.isfinite(parsed) or parsed <= 0:
        logger.warning(
            "plan door: ignoring non-positive %s; using default %.1fs",
            FIRST_TOKEN_TIMEOUT_ENV,
            DEFAULT_FIRST_TOKEN_TIMEOUT_SECONDS,
        )
        return DEFAULT_FIRST_TOKEN_TIMEOUT_SECONDS
    return max(MIN_FIRST_TOKEN_TIMEOUT_SECONDS, min(MAX_FIRST_TOKEN_TIMEOUT_SECONDS, parsed))


CONCURRENT_CALLS = resolve_concurrent_calls()
MAX_INFLIGHT_PER_SEAT = resolve_max_inflight_per_seat()
FIRST_TOKEN_TIMEOUT_SECONDS = resolve_first_token_timeout()


def door_token(env: Mapping[str, str] | None = None) -> str:
    return ((env if env is not None else os.environ).get(TOKEN_ENV) or "").strip()


def authorized(authorization: str | None, env: Mapping[str, str] | None = None) -> bool:
    expected = door_token(env)
    supplied = ""
    if isinstance(authorization, str) and authorization.startswith("Bearer "):
        supplied = authorization[7:].strip()
    return bool(expected) and hmac.compare_digest(supplied.encode("utf-8"), expected.encode("utf-8"))


def plan_slug(model: Any) -> str:
    """The plan's own name for a Katailyst model id: ``openai/gpt-5.6-sol`` -> ``gpt-5.6-sol``."""
    if not isinstance(model, str) or not model.strip():
        raise PlanDoorError(400, "invalid_request", "model is required")
    value = model.strip()
    if "/" in value:
        if not value.startswith(MODEL_PREFIX):
            raise PlanDoorError(404, "model_not_on_plan", "only OpenAI models run on a ChatGPT plan")
        value = value[len(MODEL_PREFIX):]
    if not value or "/" in value:
        raise PlanDoorError(404, "model_not_on_plan", "only OpenAI models run on a ChatGPT plan")
    return value


def _text_of(content: Any) -> str:
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        return "\n".join(
            str(part.get("text") or "")
            for part in content
            if isinstance(part, Mapping) and part.get("type") in {"text", "input_text"}
        )
    return "" if content is None else str(content)


def _effort(body: Mapping[str, Any]) -> str | None:
    raw = body.get("reasoning_effort")
    if isinstance(raw, str) and not raw.strip():
        raw = None
    if raw is None:
        reasoning = body.get("reasoning")
        if reasoning is None:
            return None
        if not isinstance(reasoning, Mapping):
            raise PlanDoorError(400, "invalid_request", "reasoning must be an object")
        if reasoning.get("enabled") is False:
            return None
        raw = reasoning.get("effort")
        if raw is None or (isinstance(raw, str) and not raw.strip()):
            return None
    if not isinstance(raw, str):
        raise PlanDoorError(
            400,
            "invalid_request",
            f"reasoning_effort must be one of: {', '.join(REASONING_EFFORT_ORDER)}",
        )
    value = raw.strip().lower()
    if value not in ALLOWED_REASONING_EFFORTS:
        raise PlanDoorError(
            400,
            "invalid_request",
            f"unsupported reasoning_effort; expected one of: {', '.join(REASONING_EFFORT_ORDER)}",
        )
    return value


def _is_gpt6_or_astra_slug(slug: str) -> bool:
    bare = slug.strip().lower().rsplit("/", 1)[-1]
    return bare.startswith("gpt-6") or "astra" in bare


def _clamp_to_supported(effort: str, supported: tuple[str, ...]) -> str | None:
    if not supported:
        return None
    if effort in supported:
        return effort
    if effort not in ALLOWED_REASONING_EFFORTS:
        return None
    rank = REASONING_EFFORT_ORDER.index(effort)
    ordered = sorted(
        (REASONING_EFFORT_ORDER.index(item), item)
        for item in supported
        if item in ALLOWED_REASONING_EFFORTS
    )
    if not ordered:
        return None
    if rank < ordered[0][0]:
        return ordered[0][1]
    if rank > ordered[-1][0]:
        return ordered[-1][1]
    lower = [item for idx, item in ordered if idx <= rank]
    return lower[-1] if lower else ordered[0][1]


def _hermes_clamp(effort: str, slug: str) -> str | None:
    """Clamp a validated reasoning effort to what the Codex backend accepts for ``slug``.

    GPT-6.x / Astra models (including ``gpt-6.2-astra`` and ``gpt-6.2-sol``) support
    ``low``..``max`` on Codex (flooring ``none``/``minimal`` to ``low``); Hermes' pinned
    ``codex_supported_efforts`` only lists ``gpt-6-astra``, so GPT-6/Astra slugs are
    clamped here before delegating older model families to Hermes.
    """
    if _is_gpt6_or_astra_slug(slug):
        return _clamp_to_supported(effort, GPT6_REASONING_EFFORTS)
    try:
        from agent.reasoning_effort import clamp_effort, codex_supported_efforts
    except ImportError:
        return _clamp_to_supported(effort, DEFAULT_REASONING_EFFORTS)
    return clamp_effort(effort, codex_supported_efforts(slug))


def _convert_tools(raw_tools: Any) -> list[dict[str, Any]]:
    if not isinstance(raw_tools, (list, tuple)):
        return []
    tools: list[dict[str, Any]] = []
    for tool in raw_tools:
        if not isinstance(tool, Mapping):
            continue
        function = tool.get("function") if isinstance(tool.get("function"), Mapping) else None
        if function is not None:
            name = function.get("name")
            if not isinstance(name, str) or not name:
                continue
            converted: dict[str, Any] = {
                "type": "function",
                "name": name,
                "description": function.get("description") or "",
                "parameters": function.get("parameters") or {"type": "object", "properties": {}},
            }
            if isinstance(function.get("strict"), bool):
                converted["strict"] = function["strict"]
            tools.append(converted)
            continue
        if tool.get("type") == "function" and isinstance(tool.get("name"), str) and tool["name"]:
            converted = {
                "type": "function",
                "name": tool["name"],
                "description": tool.get("description") or "",
                "parameters": tool.get("parameters") or {"type": "object", "properties": {}},
            }
            if isinstance(tool.get("strict"), bool):
                converted["strict"] = tool["strict"]
            tools.append(converted)
    return tools


def _tool_choice(choice: Any) -> Any:
    if isinstance(choice, str) and choice in {"auto", "none", "required"}:
        return choice
    if isinstance(choice, Mapping):
        function = choice.get("function")
        name = function.get("name") if isinstance(function, Mapping) else choice.get("name")
        if isinstance(name, str) and name:
            return {"type": "function", "name": name}
    return None


def _text_format(response_format: Any) -> dict[str, Any] | None:
    if not isinstance(response_format, Mapping):
        return None
    kind = response_format.get("type")
    if kind == "json_object":
        return {"type": "json_object"}
    if kind == "json_schema":
        spec = response_format.get("json_schema")
        if not isinstance(spec, Mapping) or not isinstance(spec.get("schema"), Mapping):
            raise PlanDoorError(400, "invalid_request", "json_schema needs a schema")
        out: dict[str, Any] = {
            "type": "json_schema",
            "name": str(spec.get("name") or "response"),
            "schema": spec["schema"],
        }
        if isinstance(spec.get("strict"), bool):
            out["strict"] = spec["strict"]
        if isinstance(spec.get("description"), str):
            out["description"] = spec["description"]
        return out
    return None


def responses_request(
    body: Mapping[str, Any],
    *,
    to_input: Callable[[list[dict[str, Any]]], list[dict[str, Any]]],
    clamp_effort: Callable[[str, str], str | None] = _hermes_clamp,
) -> dict[str, Any]:
    """The Codex Responses request for one chat-completions body.

    System and developer messages become ``instructions``; the rest go through Hermes' own
    chat-to-Responses converter (``to_input``), the one its agents use, so tool calls and tool
    results replay the same way. The plan refuses ``temperature``, ``top_p`` and token limits, so
    they are left out rather than sent and refused.
    """
    slug = plan_slug(body.get("model"))
    messages = body.get("messages")
    if not isinstance(messages, list) or not messages:
        raise PlanDoorError(400, "invalid_request", "messages are required")
    instructions: list[str] = []
    replay: list[dict[str, Any]] = []
    for message in messages:
        if not isinstance(message, Mapping):
            raise PlanDoorError(400, "invalid_request", "each message must be an object")
        if message.get("role") in {"system", "developer"}:
            text = _text_of(message.get("content")).strip()
            if text:
                instructions.append(text)
        else:
            replay.append(dict(message))
    text_format = _text_format(body.get("response_format"))
    if text_format and text_format["type"] == "json_object":
        # The plan refuses JSON mode (invalid_request_error: "Response input messages must contain the
        # word 'json'") unless an input message says json; the instructions do not count, and callers
        # often say it only in their system prompt. So the note goes into the input itself.
        said = " ".join(_text_of(m.get("content")) for m in replay).lower()
        if "json" not in said:
            replay.insert(0, {"role": "user", "content": JSON_MODE_INSTRUCTION})
    request: dict[str, Any] = {
        "model": slug,
        "instructions": "\n\n".join(instructions) or DEFAULT_INSTRUCTIONS,
        "input": to_input(replay) or [{"role": "user", "content": ""}],
        "store": False,
        "stream": True,
    }
    tools = _convert_tools(body.get("tools"))
    if tools:
        request["tools"] = tools
        choice = _tool_choice(body.get("tool_choice"))
        if choice is not None:
            request["tool_choice"] = choice
        if isinstance(body.get("parallel_tool_calls"), bool):
            request["parallel_tool_calls"] = body["parallel_tool_calls"]
    if text_format:
        request["text"] = {"format": text_format}
    effort = _effort(body)
    if effort:
        clamped = clamp_effort(effort, slug)
        if clamped:
            request["reasoning"] = {"effort": clamped}
    return request


def responses_passthrough_request(
    body: Mapping[str, Any],
    *,
    clamp_effort: Callable[[str, str], str | None] = _hermes_clamp,
) -> dict[str, Any]:
    """Normalize an incoming ``/plan/v1/responses`` body for the Codex Responses backend."""
    slug = plan_slug(body.get("model"))
    raw_input = body.get("input")
    instructions: list[str] = []
    raw_instructions = body.get("instructions")
    if isinstance(raw_instructions, str) and raw_instructions.strip():
        instructions.append(raw_instructions.strip())
    input_items: list[dict[str, Any]] = []
    if isinstance(raw_input, str):
        if not raw_input:
            raise PlanDoorError(400, "invalid_request", "input is required")
        input_items.append({"role": "user", "content": raw_input})
    elif isinstance(raw_input, list) and raw_input:
        for item in raw_input:
            if not isinstance(item, Mapping):
                raise PlanDoorError(400, "invalid_request", "each input item must be an object")
            if item.get("role") in {"system", "developer"} and item.get("type") in (None, "message"):
                text = _text_of(item.get("content")).strip()
                if text:
                    instructions.append(text)
            else:
                input_items.append(dict(item))
    else:
        raise PlanDoorError(400, "invalid_request", "input is required")

    text_block: dict[str, Any] | None = None
    raw_text = body.get("text")
    if raw_text is not None:
        if not isinstance(raw_text, Mapping):
            raise PlanDoorError(400, "invalid_request", "text must be an object")
        text_block = dict(raw_text)
    elif body.get("response_format") is not None:
        text_format = _text_format(body.get("response_format"))
        if text_format:
            text_block = {"format": text_format}
    if (
        text_block
        and isinstance(text_block.get("format"), Mapping)
        and text_block["format"].get("type") == "json_object"
    ):
        said = " ".join(_text_of(m.get("content")) for m in input_items).lower()
        if "json" not in said:
            input_items.insert(0, {"role": "user", "content": JSON_MODE_INSTRUCTION})

    request: dict[str, Any] = {
        "model": slug,
        "instructions": "\n\n".join(instructions) or DEFAULT_INSTRUCTIONS,
        "input": input_items or [{"role": "user", "content": ""}],
        "store": False,
        "stream": True,
    }
    tools = _convert_tools(body.get("tools"))
    if tools:
        request["tools"] = tools
        choice = _tool_choice(body.get("tool_choice"))
        if choice is not None:
            request["tool_choice"] = choice
        if isinstance(body.get("parallel_tool_calls"), bool):
            request["parallel_tool_calls"] = body["parallel_tool_calls"]
    if text_block:
        request["text"] = text_block
    effort = _effort(body)
    if effort:
        clamped = clamp_effort(effort, slug)
        if clamped:
            request["reasoning"] = {"effort": clamped}
    return request


class _FirstTokenTimeout(Exception):
    """Internal signal that a seat stalled before headers or its first SSE event."""


def _sse_events(
    lines: Iterator[str],
    *,
    first_event_deadline: float | None = None,
    clock: Callable[[], float] = time.monotonic,
    on_first_event: Callable[[], None] | None = None,
) -> Iterator[dict[str, Any]]:
    data: list[str] = []
    saw_first = False

    def _check_deadline() -> None:
        if not saw_first and first_event_deadline is not None and clock() >= first_event_deadline:
            raise _FirstTokenTimeout()

    def _emit(event: dict[str, Any]) -> dict[str, Any]:
        nonlocal saw_first
        if not saw_first:
            _check_deadline()
            saw_first = True
            if on_first_event is not None:
                on_first_event()
        return event

    for line in lines:
        _check_deadline()
        if line.startswith("data:"):
            data.append(line[5:].strip())
            continue
        if line.strip() == "" and data:
            payload = "\n".join(data)
            data = []
            if payload == "[DONE]":
                return
            try:
                event = json.loads(payload)
            except ValueError:
                continue
            if isinstance(event, dict):
                yield _emit(event)
    if data:
        try:
            event = json.loads("\n".join(data))
        except ValueError:
            return
        if isinstance(event, dict):
            yield _emit(event)


def responses_stream_chunks(response: Mapping[str, Any]) -> Iterator[str]:
    """One finished Responses answer as OpenAI Responses SSE events, ending with ``[DONE]``."""
    seq = 0

    def emit(event_type: str, payload: dict[str, Any]) -> str:
        nonlocal seq
        body = {"type": event_type, "sequence_number": seq, **payload}
        seq += 1
        return f"event: {event_type}\ndata: {json.dumps(body)}\n\n"

    initial_response = {**dict(response), "status": "in_progress", "output": []}
    yield emit("response.created", {"response": initial_response})

    for output_index, raw_item in enumerate(response.get("output") or []):
        if not isinstance(raw_item, Mapping):
            continue
        item = dict(raw_item)
        kind = item.get("type")
        item_id = str(item.get("id") or f"item_{output_index}")

        if kind == "message":
            added_item = {**item, "id": item_id, "status": "in_progress", "content": []}
            yield emit("response.output_item.added", {"output_index": output_index, "item": added_item})
            for content_index, raw_part in enumerate(item.get("content") or []):
                if not isinstance(raw_part, Mapping):
                    continue
                part = dict(raw_part)
                part_type = part.get("type")
                if part_type in {"output_text", "text"}:
                    text = str(part.get("text") or "")
                    added_part = {**part, "type": "output_text", "text": "", "annotations": list(part.get("annotations") or [])}
                    yield emit(
                        "response.content_part.added",
                        {"item_id": item_id, "output_index": output_index, "content_index": content_index, "part": added_part},
                    )
                    if text:
                        yield emit(
                            "response.output_text.delta",
                            {
                                "item_id": item_id,
                                "output_index": output_index,
                                "content_index": content_index,
                                "delta": text,
                                "logprobs": [],
                            },
                        )
                    yield emit(
                        "response.output_text.done",
                        {
                            "item_id": item_id,
                            "output_index": output_index,
                            "content_index": content_index,
                            "text": text,
                            "logprobs": [],
                        },
                    )
                    done_part = {**part, "type": "output_text", "text": text, "annotations": list(part.get("annotations") or [])}
                    yield emit(
                        "response.content_part.done",
                        {"item_id": item_id, "output_index": output_index, "content_index": content_index, "part": done_part},
                    )
                else:
                    yield emit(
                        "response.content_part.added",
                        {"item_id": item_id, "output_index": output_index, "content_index": content_index, "part": part},
                    )
                    yield emit(
                        "response.content_part.done",
                        {"item_id": item_id, "output_index": output_index, "content_index": content_index, "part": part},
                    )
            yield emit("response.output_item.done", {"output_index": output_index, "item": {**item, "id": item_id}})
        elif kind == "function_call":
            arguments = str(item.get("arguments") or "")
            added_call = {**item, "id": item_id, "status": "in_progress", "arguments": ""}
            yield emit("response.output_item.added", {"output_index": output_index, "item": added_call})
            if arguments:
                yield emit(
                    "response.function_call_arguments.delta",
                    {"item_id": item_id, "output_index": output_index, "delta": arguments},
                )
            yield emit(
                "response.function_call_arguments.done",
                {"item_id": item_id, "output_index": output_index, "arguments": arguments},
            )
            yield emit("response.output_item.done", {"output_index": output_index, "item": {**item, "id": item_id}})
        else:
            yield emit("response.output_item.added", {"output_index": output_index, "item": item})
            yield emit("response.output_item.done", {"output_index": output_index, "item": item})

    terminal = "response.incomplete" if response.get("status") == "incomplete" else "response.completed"
    yield emit(terminal, {"response": dict(response)})
    yield "data: [DONE]\n\n"


def _codex_headers(token: str) -> dict[str, str]:
    from agent.codex_headers import codex_cloudflare_headers

    return {
        **codex_cloudflare_headers(token, base_url=CODEX_BASE_URL),
        "Authorization": f"Bearer {token}",
        "Content-Type": "application/json",
        "Accept": "text/event-stream",
    }


def _hermes_input(messages: list[dict[str, Any]]) -> list[dict[str, Any]]:
    from agent.codex_responses_adapter import _chat_messages_to_responses_input

    return _chat_messages_to_responses_input(messages, native_compaction_eligible=False)


def _load_pool():
    from agent.credential_pool import load_pool

    return load_pool(PROVIDER)


class _FirstTokenStream(httpcore.NetworkStream):
    """Wraps a sync socket stream so reads/writes obey the calling thread's first-token deadline."""

    def __init__(self, inner: httpcore.NetworkStream, backend: "_FirstTokenBackend"):
        self._inner = inner
        self._backend = backend

    def read(self, max_bytes: int, timeout: float | None = None) -> bytes:
        effective = self._backend._remaining(timeout)
        if effective == 0.0:
            raise httpcore.ReadTimeout("timed out waiting for first token")
        return self._inner.read(max_bytes, timeout=effective)

    def write(self, buffer: bytes, timeout: float | None = None) -> None:
        effective = self._backend._remaining(timeout)
        if effective == 0.0:
            raise httpcore.WriteTimeout("timed out waiting for first token")
        return self._inner.write(buffer, timeout=effective)

    def close(self) -> None:
        return self._inner.close()

    def start_tls(
        self,
        ssl_context: Any,
        server_hostname: str | None = None,
        timeout: float | None = None,
    ) -> httpcore.NetworkStream:
        effective = self._backend._remaining(timeout)
        if effective == 0.0:
            self.close()
            raise httpcore.ConnectTimeout("timed out waiting for first token")
        tls_stream = self._inner.start_tls(
            ssl_context, server_hostname=server_hostname, timeout=effective
        )
        return _FirstTokenStream(tls_stream, self._backend)

    def get_extra_info(self, info: str) -> Any:
        return self._inner.get_extra_info(info)


class _FirstTokenBackend(httpcore.SyncBackend):
    """Thread-local deadline wrapper for ``httpcore.SyncBackend``.

    While armed, bounds connect/TLS/header/first-event socket I/O to ``deadline`` so a stalled
    seat aborts promptly (~5s) and fails over instead of hanging for 60s+. Disarmed as soon as
    the first SSE event arrives so long-thinking models keep the full ``CALL_TIMEOUT_SECONDS``.
    """

    def __init__(self, clock: Callable[[], float] = time.monotonic):
        super().__init__()
        self._clock = clock
        self._local = threading.local()

    def arm(self, deadline: float | None) -> None:
        self._local.deadline = deadline

    def _remaining(self, timeout: float | None) -> float | None:
        deadline = getattr(self._local, "deadline", None)
        if deadline is None:
            return timeout
        remaining = deadline - self._clock()
        if remaining <= 0:
            return 0.0
        return remaining if timeout is None else min(timeout, remaining)

    def connect_tcp(
        self,
        host: str,
        port: int,
        timeout: float | None = None,
        local_address: str | None = None,
        socket_options: Any = None,
    ) -> httpcore.NetworkStream:
        effective = self._remaining(timeout)
        if effective == 0.0:
            raise httpcore.ConnectTimeout("timed out waiting for first token")
        stream = super().connect_tcp(
            host,
            port,
            timeout=effective,
            local_address=local_address,
            socket_options=socket_options,
        )
        return _FirstTokenStream(stream, self)


class PlanDoor:
    """Asks the signed-in plans, one account after another, for one model call."""

    def __init__(
        self,
        *,
        pool_loader: Callable[[], Any] = _load_pool,
        client_factory: Callable[[], httpx.Client] | None = None,
        headers_for: Callable[[str], dict[str, str]] = _codex_headers,
        to_input: Callable[[list[dict[str, Any]]], list[dict[str, Any]]] = _hermes_input,
        clamp_effort: Callable[[str, str], str | None] = _hermes_clamp,
        clock: Callable[[], float] = time.monotonic,
        base_url: str = CODEX_BASE_URL,
        max_concurrent_calls: int | None = None,
        max_inflight_per_seat: int | None = None,
        first_token_timeout_seconds: float | None = None,
        stall_cooldown_seconds: float = STALL_COOLDOWN_SECONDS,
    ):
        self._pool_loader = pool_loader
        self._clock = clock
        self._base_url = base_url.rstrip("/")
        self._first_token_backend = _FirstTokenBackend(clock=clock)
        self._client_factory = client_factory or self._make_default_client
        self._headers_for = headers_for
        self._to_input = to_input
        self._clamp_effort = clamp_effort
        self._max_concurrent_calls = (
            max(MIN_CONCURRENT_CALLS, min(MAX_CONCURRENT_CALLS, int(max_concurrent_calls)))
            if max_concurrent_calls is not None
            else None
        )
        self._max_inflight_per_seat = (
            max(MIN_MAX_INFLIGHT_PER_SEAT, min(MAX_MAX_INFLIGHT_PER_SEAT, int(max_inflight_per_seat)))
            if max_inflight_per_seat is not None
            else None
        )
        if first_token_timeout_seconds is not None:
            parsed_ft = float(first_token_timeout_seconds)
            if not math.isfinite(parsed_ft) or parsed_ft <= 0:
                raise ValueError("first_token_timeout_seconds must be a positive finite number")
            self._first_token_timeout_seconds: float | None = max(
                MIN_FIRST_TOKEN_TIMEOUT_SECONDS,
                min(MAX_FIRST_TOKEN_TIMEOUT_SECONDS, parsed_ft),
            )
        else:
            self._first_token_timeout_seconds = None
        self._stall_cooldown_seconds = max(0.0, float(stall_cooldown_seconds))
        self._cache_lock = threading.Lock()
        self._models_refresh_lock = threading.Lock()
        self._degraded_lock = threading.Lock()
        self._inflight_lock = threading.Lock()
        # Active concurrent calls per seat entry id so bursts overflow cleanly across ready seats.
        self._inflight_by_seat: dict[str, int] = {}
        # In-memory short cooldown per stalled seat id -> monotonic expiry timestamp.
        self._degraded_until: dict[str, float] = {}
        # Bundled (fetched_at, union_slugs, per_account_slugs) so per-account capability expires with the union.
        self._models_cache: tuple[float, list[str], dict[str, frozenset[str]]] | None = None
        # The last call the door refused or could not serve: its kind, status and when. Never a message body.
        self.last_failure: dict[str, Any] | None = None

    def _make_default_client(self) -> httpx.Client:
        client = httpx.Client(
            timeout=httpx.Timeout(CALL_TIMEOUT_SECONDS, connect=10.0),
            follow_redirects=False,
        )
        transports = [getattr(client, "_transport", None), *getattr(client, "_mounts", {}).values()]
        for transport in transports:
            pool = getattr(transport, "_pool", None)
            if pool is not None and hasattr(pool, "_network_backend"):
                pool._network_backend = self._first_token_backend
        return client

    def call_capacity(self) -> int:
        if self._max_concurrent_calls is not None:
            return self._max_concurrent_calls
        return resolve_concurrent_calls()

    def max_inflight_per_seat(self) -> int:
        if self._max_inflight_per_seat is not None:
            return self._max_inflight_per_seat
        return resolve_max_inflight_per_seat()

    def _acquire_seat(self, entry_id: str) -> None:
        with self._inflight_lock:
            self._inflight_by_seat[entry_id] = self._inflight_by_seat.get(entry_id, 0) + 1

    def _release_seat(self, entry_id: str) -> None:
        with self._inflight_lock:
            remaining = self._inflight_by_seat.get(entry_id, 0) - 1
            if remaining <= 0:
                self._inflight_by_seat.pop(entry_id, None)
            else:
                self._inflight_by_seat[entry_id] = remaining

    @staticmethod
    def _affinity_key(request: Mapping[str, Any], raw_body: Mapping[str, Any] | None = None) -> str | None:
        """Derive a stable cache-affinity key from an explicit prompt_cache_key or long static instructions."""
        if raw_body is not None:
            explicit = raw_body.get("prompt_cache_key")
            if isinstance(explicit, str) and explicit.strip():
                return explicit.strip()
        instructions = request.get("instructions")
        if isinstance(instructions, str):
            trimmed = instructions.strip()
            if trimmed and trimmed != DEFAULT_INSTRUCTIONS and len(trimmed) >= 512:
                return trimmed
        return None

    def _select_and_acquire_seat(
        self,
        candidates: list[Any],
        *,
        tried: set[str],
        model_slug: str,
        affinity_key: str | None = None,
    ) -> tuple[Any | None, bool, bool]:
        """Pick and reserve a ready seat: sticky prefix-cache seat below cap when affinity_key is set, else fill-first/least-loaded."""
        skipped_for_model = False
        skipped_degraded = False
        eligible: list[Any] = []
        for candidate in candidates:
            if candidate.id in tried:
                continue
            known = self._known_models(candidate.id)
            if known is not None and model_slug not in known:
                skipped_for_model = True
                continue
            if self._is_seat_degraded(candidate.id):
                skipped_degraded = True
                continue
            eligible.append(candidate)
        if not eligible:
            return None, skipped_for_model, skipped_degraded
        cap = self.max_inflight_per_seat()
        ordered = eligible
        if affinity_key and len(eligible) > 1:
            digest = hashlib.sha256(affinity_key.encode("utf-8")).digest()
            slot = int.from_bytes(digest[:4], "big") % len(eligible)
            ordered = eligible[slot:] + eligible[:slot]
        with self._inflight_lock:
            chosen = next(
                (item for item in ordered if self._inflight_by_seat.get(item.id, 0) < cap),
                None,
            )
            if chosen is None:
                chosen = min(ordered, key=lambda item: self._inflight_by_seat.get(item.id, 0))
            self._inflight_by_seat[chosen.id] = self._inflight_by_seat.get(chosen.id, 0) + 1
        return chosen, skipped_for_model, skipped_degraded

    def first_token_timeout_seconds(self) -> float:
        if self._first_token_timeout_seconds is not None:
            return self._first_token_timeout_seconds
        return resolve_first_token_timeout()

    def clear_degraded_seats(self) -> None:
        """Clear transient first-token stall cooldowns (e.g. after a seat is added or re-authed)."""
        with self._degraded_lock:
            self._degraded_until.clear()

    def _is_seat_degraded(self, entry_id: str) -> bool:
        now = self._clock()
        with self._degraded_lock:
            until = self._degraded_until.get(entry_id)
            if until is None:
                return False
            if now >= until:
                self._degraded_until.pop(entry_id, None)
                return False
            return True

    def _mark_seat_degraded(self, entry_id: str) -> None:
        if self._stall_cooldown_seconds <= 0:
            return
        now = self._clock()
        with self._degraded_lock:
            expired = [key for key, until in self._degraded_until.items() if now >= until]
            for key in expired:
                self._degraded_until.pop(key, None)
            self._degraded_until[entry_id] = now + self._stall_cooldown_seconds

    def note_failure(self, kind: str, status: int | None) -> None:
        """Remember the last refused or failed call, so Katailyst's Health line can say when the plans last missed."""
        self.last_failure = {
            "kind": kind,
            "status": status,
            "at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        }

    def invalidate_models_cache(self) -> None:
        """Drop the cached model union and per-account map so a new seat is visible immediately."""
        with self._cache_lock:
            self._models_cache = None

    def _known_models(self, entry_id: str) -> frozenset[str] | None:
        now = self._clock()
        with self._cache_lock:
            cache = self._models_cache
            if cache is None or now - cache[0] >= MODELS_CACHE_SECONDS:
                return None
            return cache[2].get(entry_id)

    def _forget_account_model(self, entry_id: str, model_slug: str) -> None:
        with self._cache_lock:
            cache = self._models_cache
            if cache is None:
                return
            known = cache[2].get(entry_id)
            if known is None or model_slug not in known:
                return
            updated = dict(cache[2])
            updated[entry_id] = known - {model_slug}
            self._models_cache = (cache[0], cache[1], updated)

    @staticmethod
    def _ready_entries(pool: Any) -> list[Any]:
        """Ready accounts in pool preference order starting at ``pool.select()``, wrapping around."""
        if pool is None:
            return []
        selected = pool.select()
        if selected is None:
            return []
        entries = list(pool.entries())
        start = next((i for i, item in enumerate(entries) if item.id == selected.id), None)
        ordered = entries[start:] + entries[:start] if start is not None else [selected, *entries]
        wall_now = time.time()
        return [
            item for item in ordered
            if item.id == selected.id
            or (_state(item, wall_now) == "ready" and bool(str(getattr(item, "runtime_api_key", "") or "").strip()))
        ]

    @staticmethod
    def _entry_still_alive(pool: Any, entry_id: str) -> bool:
        """True unless the entry was removed or already marked ``dead`` (e.g. terminal refresh revocation)."""
        current = next((item for item in pool.entries() if item.id == entry_id), None)
        return current is not None and getattr(current, "last_status", None) != "dead"

    def _execute_responses(
        self,
        request: Mapping[str, Any],
        *,
        single_attempt: bool = False,
        affinity_key: str | None = None,
    ) -> dict[str, Any]:
        model_slug = str(request["model"])
        pool = self._pool_loader()
        ft_timeout = self.first_token_timeout_seconds()
        tried: set[str] = set()
        refreshed: set[str] = set()
        retry_entry: Any = None
        model_refused = False
        skipped_for_model = False
        stalled = False
        skipped_degraded = False
        with self._client_factory() as client:
            while not single_attempt or not tried:
                entry = None
                if retry_entry is not None:
                    entry = retry_entry
                    retry_entry = None
                    self._acquire_seat(entry.id)
                else:
                    entry, iter_skipped_model, iter_skipped_degraded = self._select_and_acquire_seat(
                        self._ready_entries(pool),
                        tried=tried,
                        model_slug=model_slug,
                        affinity_key=affinity_key,
                    )
                    skipped_for_model = skipped_for_model or iter_skipped_model
                    skipped_degraded = skipped_degraded or iter_skipped_degraded
                if entry is None:
                    break
                tried.add(entry.id)
                deadline = self._clock() + ft_timeout
                saw_first_event = False
                self._first_token_backend.arm(deadline)
                try:
                    with client.stream(
                        "POST",
                        f"{self._base_url}/responses",
                        headers=self._headers_for(entry.runtime_api_key),
                        json=request,
                    ) as answer:
                        if answer.status_code != 200:
                            if single_attempt:
                                # Do not read or persist a provider error, refresh, or submit to a second seat.
                                raise private_failure(answer.status_code)
                            self._first_token_backend.arm(self._clock() + max(ft_timeout, 2.0))
                            if answer.status_code == 401:
                                answer.read()
                                self._first_token_backend.arm(None)
                                # A stale access token: refresh it once and ask the same account again.
                                if entry.id not in refreshed:
                                    fresh = pool.try_refresh_matching(credential_id=entry.id)
                                    if fresh is not None:
                                        logger.info("plan door: account %s's sign-in was refreshed", len(tried))
                                        refreshed.add(entry.id)
                                        retry_entry = fresh
                                        continue
                                # Preserve terminal STATUS_DEAD if refresh already revoked the entry.
                                if self._entry_still_alive(pool, entry.id):
                                    pool.mark_exhausted_and_rotate(
                                        status_code=401,
                                        credential_id=entry.id,
                                        error_context=_error_context(answer),
                                    )
                                continue
                            if answer.status_code in REST_STATUSES or (
                                answer.status_code == 403 and _account_refusal(answer)
                            ):
                                logger.info(
                                    "plan door: account %s answered %s, trying the next one",
                                    len(tried),
                                    answer.status_code,
                                )
                                pool.mark_exhausted_and_rotate(
                                    status_code=answer.status_code,
                                    credential_id=entry.id,
                                    error_context=_error_context(answer),
                                )
                                continue
                            if answer.status_code == 404 or (
                                answer.status_code == 400 and self._model_refused(answer)
                            ):
                                # Mixed-tier pool: this account lacks the model (do not rest it; it can still serve
                                # models on its own tier), so try the next ready account in the pool.
                                model_refused = True
                                self._forget_account_model(entry.id, model_slug)
                                logger.info(
                                    "plan door: account %s does not offer %s, trying the next one",
                                    len(tried),
                                    model_slug,
                                )
                                continue
                            # A refusal not about one account (an edge challenge, a server fault) rests nobody.
                            answer.read()
                            raise PlanDoorError(502, "plan_error", f"the plan answered {answer.status_code}")

                        if self._clock() >= deadline:
                            raise _FirstTokenTimeout()

                        def _on_first_event() -> None:
                            nonlocal saw_first_event
                            saw_first_event = True
                            self._first_token_backend.arm(None)

                        try:
                            finished = collect_response(
                                _sse_events(
                                    answer.iter_lines(),
                                    first_event_deadline=deadline,
                                    clock=self._clock,
                                    on_first_event=_on_first_event,
                                ),
                                private=single_attempt,
                            )
                        except PlanDoorError as error:
                            if single_attempt or error.status != 429:
                                raise
                            logger.info("plan door: account %s ran out mid-call, trying the next one", len(tried))
                            pool.mark_exhausted_and_rotate(
                                status_code=429,
                                credential_id=entry.id,
                                error_context={"reason": error.kind, "message": error.message},
                            )
                            continue
                except (httpx.TimeoutException, _FirstTokenTimeout):
                    if single_attempt or saw_first_event:
                        raise PlanDoorError(
                            504,
                            "plan_timeout",
                            "the plan timed out before finishing this call",
                        )
                    stalled = True
                    self._mark_seat_degraded(entry.id)
                    logger.warning(
                        "plan door: account %s stalled before first token (%.1fs), trying the next one",
                        len(tried),
                        ft_timeout,
                    )
                    continue
                finally:
                    self._first_token_backend.arm(None)
                    self._release_seat(entry.id)
                return finished
        if stalled or skipped_degraded:
            raise PlanDoorError(
                504,
                "plan_timeout",
                "signed-in plans timed out before first token; use the Gateway",
            )
        if model_refused or skipped_for_model:
            raise PlanDoorError(404, "model_not_on_plan", f"{model_slug} is not on the plan")
        raise PlanDoorError(429, "plans_busy", "every signed-in plan is resting; use the Gateway")

    def complete(self, body: Mapping[str, Any], *, single_attempt: bool = False) -> dict[str, Any]:
        request = responses_request(body, to_input=self._to_input, clamp_effort=self._clamp_effort)
        requested = str(body.get("model"))
        affinity = self._affinity_key(request, body)
        finished = self._execute_responses(request, single_attempt=single_attempt, affinity_key=affinity)
        return chat_completion(finished, requested)

    def complete_single_attempt(self, body: Mapping[str, Any]) -> dict[str, Any]:
        try:
            return self.complete(body, single_attempt=True)
        except PlanDoorError as error:
            status = error.status
        except Exception:
            # A converter, account store or transport can include private input in its exception.
            status = 502
        raise private_failure(status)

    def complete_responses(self, body: Mapping[str, Any]) -> dict[str, Any]:
        request = responses_passthrough_request(body, clamp_effort=self._clamp_effort)
        requested = str(body.get("model"))
        affinity = self._affinity_key(request, body)
        finished = self._execute_responses(request, affinity_key=affinity)
        return {
            **finished,
            "object": str(finished.get("object") or "response"),
            "model": requested,
            "plan": plan_receipt(finished, requested),
        }

    @staticmethod
    def _model_refused(answer: httpx.Response) -> bool:
        text = answer.read().decode("utf-8", "replace").lower()
        return "model" in text and ("not supported" in text or "does not exist" in text or "unsupported" in text)

    def _fetch_entry_models(self, client: httpx.Client, pool: Any, entry: Any) -> tuple[str, frozenset[str] | None, int | None]:
        """Fetch one ready account's Codex model slugs; never raises on per-account network/JSON errors."""
        try:
            answer = client.get(
                f"{self._base_url}/models",
                params={"client_version": "1.0.0"},
                headers=self._headers_for(entry.runtime_api_key),
                timeout=MODELS_ACCOUNT_TIMEOUT,
            )
            if answer.status_code == 401:
                try:
                    fresh = pool.try_refresh_matching(credential_id=entry.id)
                except Exception:  # noqa: BLE001 — one broken refresh must not abort other accounts
                    fresh = None
                if fresh is not None:
                    answer = client.get(
                        f"{self._base_url}/models",
                        params={"client_version": "1.0.0"},
                        headers=self._headers_for(fresh.runtime_api_key),
                        timeout=MODELS_ACCOUNT_TIMEOUT,
                    )
        except httpx.HTTPError:
            return entry.id, None, None
        if answer.status_code != 200:
            return entry.id, None, answer.status_code
        try:
            data = answer.json()
        except ValueError:
            return entry.id, None, answer.status_code
        slugs = frozenset(
            item["slug"].strip()
            for item in (data.get("models") if isinstance(data, dict) else None) or []
            if isinstance(item, dict) and isinstance(item.get("slug"), str) and item["slug"].strip()
        )
        if not slugs:
            return entry.id, None, answer.status_code
        return entry.id, slugs, 200

    def models(self) -> list[str]:
        """The models the signed-in plans offer, unioned across every ready account, kept ten minutes."""
        now = self._clock()
        with self._cache_lock:
            if self._models_cache and now - self._models_cache[0] < MODELS_CACHE_SECONDS:
                return self._models_cache[1]
        with self._models_refresh_lock:
            now = self._clock()
            with self._cache_lock:
                if self._models_cache and now - self._models_cache[0] < MODELS_CACHE_SECONDS:
                    return self._models_cache[1]
            pool = self._pool_loader()
            candidates = self._ready_entries(pool)
            if not candidates:
                raise PlanDoorError(429, "plans_busy", "no signed-in plan is available")
            union: set[str] = set()
            account_models: dict[str, frozenset[str]] = {}
            last_status: int | None = None
            succeeded = 0
            with self._client_factory() as client:
                if len(candidates) == 1:
                    results = [self._fetch_entry_models(client, pool, candidates[0])]
                else:
                    with ThreadPoolExecutor(max_workers=min(len(candidates), self.call_capacity())) as executor:
                        results = list(executor.map(lambda item: self._fetch_entry_models(client, pool, item), candidates))
            for entry_id, slugs, status in results:
                if slugs is None:
                    if status is not None:
                        last_status = status
                    continue
                succeeded += 1
                account_models[entry_id] = slugs
                union.update(slugs)
            if not succeeded:
                if last_status is None:
                    raise PlanDoorError(502, "plan_unreachable", "the plan could not be reached")
                raise PlanDoorError(502, "plan_error", f"the plan's model list answered {last_status}")
            sorted_slugs = sorted(union)
            with self._cache_lock:
                self._models_cache = (now, sorted_slugs, account_models)
            return sorted_slugs

    def accounts(self) -> dict[str, Any]:
        """How many plans are signed in, how many can take a call now, and each one's state.

        Accounts are listed by position only: a sign-in's label can be an email address.
        """
        pool = self._pool_loader()
        entries = list(pool.entries()) if pool is not None else []
        now = time.time()
        with self._inflight_lock:
            inflight_snapshot = dict(self._inflight_by_seat)
        listed = []
        for index, entry in enumerate(entries, start=1):
            expires = _token_expiry(entry.access_token)
            state = _state(entry, now)
            if state == "ready" and self._is_seat_degraded(entry.id):
                state = "degraded"
            listed.append({
                "account": index,
                "state": state,
                "inFlight": inflight_snapshot.get(entry.id, 0),
                "resetAt": reset_at(getattr(entry, "last_error_reset_at", None), now) if state == "resting" else None,
                "signInExpiresInHours": None if expires is None else round((expires - now) / 3600, 1),
            })
        return {
            # Preserve legacy credential counts for older clients. New clients use the distinct inventory.
            "inventory": account_inventory(entries, listed),
            "signedIn": len(entries),
            "available": sum(1 for item in listed if item["state"] == "ready"),
            "maxInFlightPerSeat": self.max_inflight_per_seat(),
            "accounts": listed,
        }

    def keep_signed_in(self) -> dict[str, int]:
        """Refresh each sign-in whose access token runs out soon, so an account Alec does not use for a
        while is still signed in when its turn comes. Fill-first use leaves the later accounts idle
        for days, and Hermes only refreshes an account when it is about to use it."""
        pool = self._pool_loader()
        entries = pool.entries() if pool is not None else []
        now = time.time()
        counts = {"checked": len(entries), "refreshed": 0, "failed": 0}
        for index, entry in enumerate(entries, start=1):
            if _state(entry, now) == "signed_out":
                counts["failed"] += 1
                continue
            expires = _token_expiry(entry.access_token)
            if expires is None or expires - now > REFRESH_AHEAD_SECONDS:
                continue
            try:
                fresh = pool.try_refresh_matching(credential_id=entry.id)
            except Exception as error:  # noqa: BLE001 — one account's failure must not stop the others
                logger.warning("plan door: account %s could not be refreshed (%s)", index, type(error).__name__)
                fresh = None
            if fresh is None:
                counts["failed"] += 1
                logger.warning("plan door: account %s's sign-in could not be refreshed; it needs signing in again", index)
            else:
                counts["refreshed"] += 1
        return counts


def _state(entry: Any, now: float) -> str:
    status = getattr(entry, "last_status", None)
    if status == "dead":
        return "signed_out"
    if status == "exhausted":
        reset = getattr(entry, "last_error_reset_at", None)
        if not isinstance(reset, (int, float)) or reset > now:
            return "resting"
    return "ready"


def _token_expiry(token: Any) -> float | None:
    """The ``exp`` of a JWT access token, read without verifying it (it is our own sign-in)."""
    exp = decode_jwt_claims(token).get("exp")
    return float(exp) if isinstance(exp, (int, float)) else None


def _error_body(answer: httpx.Response) -> Any:
    try:
        return json.loads(answer.read() or b"null")
    except (ValueError, httpx.HTTPError):
        return None


def _account_refusal(answer: httpx.Response) -> bool:
    """A 403 rests the account only when the plan says, in its own JSON, why this account was refused.

    An edge challenge or a throttle on this server's address comes back as a page, not as the plan's
    error object, and resting every account for it would take the plans away from everyone for an hour.
    """
    body = _error_body(answer)
    error = body.get("error") if isinstance(body, dict) else None
    detail = body.get("detail") if isinstance(body, dict) else None
    return isinstance(error, dict) or isinstance(detail, (dict, str))


def _error_context(answer: httpx.Response) -> dict[str, Any]:
    """What Hermes' pool needs to rest an account until its plan resets, not for a flat hour."""
    body = _error_body(answer)
    payload = body.get("error") if isinstance(body, dict) and isinstance(body.get("error"), dict) else body
    context: dict[str, Any] = {}
    if isinstance(payload, dict):
        reason = payload.get("code") or payload.get("type")
        if isinstance(reason, str) and reason.strip():
            context["reason"] = reason.strip()
        message = payload.get("message")
        if isinstance(message, str) and message.strip():
            context["message"] = message.strip()
        if payload.get("resets_at") not in (None, ""):
            context["resets_at"] = payload["resets_at"]
        elif isinstance(payload.get("resets_in_seconds"), (int, float)):
            context["resets_at"] = time.time() + float(payload["resets_in_seconds"])
    retry_after = answer.headers.get("retry-after")
    if retry_after and "resets_at" not in context:
        try:
            context["resets_at"] = time.time() + float(retry_after)
        except ValueError:
            pass
    return context


KEEPER_INTERVAL_SECONDS = 6 * 60 * 60


def _start_keeper(door: PlanDoor) -> None:
    """Every six hours, refresh the sign-ins that run out soon (``PlanDoor.keep_signed_in``)."""

    def run() -> None:
        while True:
            try:
                counts = door.keep_signed_in()
                logger.info("plan door keeper: %s", counts)
            except Exception as error:  # noqa: BLE001 — the keeper never takes the server down
                logger.warning("plan door keeper: skipped this round (%s)", type(error).__name__)
            time.sleep(KEEPER_INTERVAL_SECONDS)

    threading.Thread(target=run, name="plan-door-keeper", daemon=True).start()


def _load_oauth_module() -> Any:
    import sys

    existing = sys.modules.get("plan_door_oauth")
    if existing is not None:
        return existing
    try:
        import plan_door_oauth  # type: ignore[import-not-found]

        return plan_door_oauth
    except ImportError:
        import importlib.util
        from pathlib import Path

        sibling = Path(__file__).resolve().with_name("plan_door_oauth.py")
        spec = importlib.util.spec_from_file_location("plan_door_oauth", sibling)
        if spec is None or spec.loader is None:
            raise
        module = importlib.util.module_from_spec(spec)
        sys.modules["plan_door_oauth"] = module
        try:
            spec.loader.exec_module(module)
        except Exception:
            sys.modules.pop("plan_door_oauth", None)
            raise
        return module


def install(
    app: Any,
    door: PlanDoor | None = None,
    *,
    keeper: bool | None = None,
    oauth_manager: Any | None = None,
    on_accounts_changed: Callable[[], None] | None = None,
) -> PlanDoor:
    """Add the door's routes to the server's FastAPI app, and start the sign-in keeper.

    The keeper runs only where the door is switched on (its key is set) unless told otherwise.
    """
    if keeper is None:
        keeper = bool(door_token())
    import anyio
    from fastapi import Header, Request
    from fastapi.concurrency import run_in_threadpool
    from fastapi.responses import JSONResponse, StreamingResponse

    door = door or PlanDoor()
    oauth_mod = _load_oauth_module()
    oauth = oauth_manager or oauth_mod.PlanDoorOAuthManager()
    capacity = door.call_capacity()
    lane = anyio.CapacityLimiter(capacity)
    worker_lane = anyio.CapacityLimiter(capacity)
    no_store_headers = {"Cache-Control": "no-store"}
    if keeper:
        _start_keeper(door)

    def refusal(error: PlanDoorError, *, no_store: bool = False) -> JSONResponse:
        return JSONResponse(
            error.body(),
            status_code=error.status,
            headers=no_store_headers if no_store else None,
        )

    def closed(authorization: str | None, *, no_store: bool = False) -> JSONResponse | None:
        if not door_token():
            return refusal(
                PlanDoorError(503, "plan_door_off", "the plan door is not configured"),
                no_store=no_store,
            )
        if not authorized(authorization):
            return refusal(
                PlanDoorError(401, "unauthorized", "unauthorized"),
                no_store=no_store,
            )
        return None

    async def accounts_payload() -> dict[str, Any]:
        summary = await run_in_threadpool(door.accounts)
        # How busy the door is (a call past the capacity is refused as door_full) and its last miss.
        return {
            **summary,
            "callsRunning": int(lane.borrowed_tokens),
            "callCapacity": int(lane.total_tokens),
            "lastFailure": door.last_failure,
        }

    async def _handle_model_call(
        request: Request,
        authorization: str | None,
        *,
        runner: Callable[[Mapping[str, Any]], dict[str, Any]],
        streamer: Callable[[Mapping[str, Any]], Iterator[str]],
        private: bool = False,
    ):
        if (shut := closed(authorization)) is not None:
            return shut
        try:
            body = await request.json()
        except ValueError:
            return refusal(PlanDoorError(400, "invalid_request", "the body is not JSON"))
        if not isinstance(body, dict):
            return refusal(PlanDoorError(400, "invalid_request", "the body must be an object"))
        borrower = object()
        try:
            lane.acquire_on_behalf_of_nowait(borrower)
        except anyio.WouldBlock:
            # 503, not 429: the plans are not resting, the door is full, so Katailyst keeps asking it.
            door.note_failure("door_full", 503)
            return refusal(PlanDoorError(503, "door_full", "the door is answering as many calls as it takes at once"))
        started = time.monotonic()
        try:
            result = await anyio.to_thread.run_sync(runner, body, limiter=worker_lane)
        except PlanDoorError as error:
            logger.info("plan door: %s (%s) after %.1fs: %s", error.kind, error.status, time.monotonic() - started, error.message)
            door.note_failure(error.kind, error.status)
            return refusal(error)
        except httpx.HTTPError as error:
            logger.warning("plan door: the plan could not be reached (%s)", type(error).__name__)
            door.note_failure("plan_unreachable", 502)
            return refusal(PlanDoorError(502, "plan_unreachable", "the plan could not be reached"))
        finally:
            lane.release_on_behalf_of(borrower)
        logger.info("plan door: %s answered in %.1fs", "private request" if private else result["model"], time.monotonic() - started)
        if body.get("stream") is True:
            return StreamingResponse(streamer(result), media_type="text/event-stream")
        return JSONResponse(result)

    @app.post("/plan/v1/chat/completions")
    async def plan_chat_completions(request: Request, authorization: str | None = Header(default=None)):
        return await _handle_model_call(
            request,
            authorization,
            runner=door.complete,
            streamer=stream_chunks,
        )

    @app.post("/plan/v1/chat/completions/single-attempt")
    async def plan_chat_single_attempt(request: Request, authorization: str | None = Header(default=None)):
        return await _handle_model_call(
            request, authorization, runner=door.complete_single_attempt, streamer=stream_chunks, private=True,
        )

    @app.post("/plan/v1/responses")
    async def plan_responses(request: Request, authorization: str | None = Header(default=None)):
        return await _handle_model_call(
            request,
            authorization,
            runner=door.complete_responses,
            streamer=responses_stream_chunks,
        )

    @app.get("/plan/v1/models")
    async def plan_models(authorization: str | None = Header(default=None)):
        if (shut := closed(authorization)) is not None:
            return shut
        try:
            slugs = await run_in_threadpool(door.models)
        except PlanDoorError as error:
            return refusal(error)
        except httpx.HTTPError:
            return refusal(PlanDoorError(502, "plan_unreachable", "the plan could not be reached"))
        return JSONResponse({"object": "list", "data": [{"id": f"{MODEL_PREFIX}{slug}", "object": "model"} for slug in slugs]})

    @app.get("/plan/v1/accounts")
    async def plan_accounts(authorization: str | None = Header(default=None)):
        if (shut := closed(authorization)) is not None:
            return shut
        return JSONResponse(await accounts_payload())

    def _on_seat_saved() -> None:
        door.invalidate_models_cache()
        door.clear_degraded_seats()
        if on_accounts_changed is not None:
            try:
                on_accounts_changed()
            except Exception as error:  # noqa: BLE001 — seat is already saved on disk
                logger.warning("plan door oauth: accounts-changed hook failed (%s)", type(error).__name__)

    oauth_mod.install_oauth_routes(
        app,
        oauth=oauth,
        closed=lambda auth: closed(auth, no_store=True),
        refusal=lambda status, kind, message: refusal(
            PlanDoorError(status, kind, message), no_store=True
        ),
        accounts_payload=accounts_payload,
        on_seat_saved=_on_seat_saved,
    )

    return door
