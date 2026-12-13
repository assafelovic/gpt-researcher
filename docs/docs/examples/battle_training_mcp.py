"""Fail-closed Streamable HTTP MCP example for battle.training with GPT Researcher.

Connects GPT Researcher's Streamable HTTP MCP configuration and the official MCP
Python client to ``https://api.battle.training/mcp`` with:

- Strict HTTPS endpoint validation (SSRF / credential / private-IP rejection).
- Hardened ``httpx.AsyncClient`` (TLS verification enabled, redirects disabled,
  explicit timeouts, optional Bearer token from ``BATTLE_TRAINING_API_KEY``).
- Least-privilege tool partitioning:
  - 12 public read-only tools enabled by default (no API key required).
  - ``whoami`` enabled only when ``BATTLE_TRAINING_API_KEY`` is configured.
  - 7 non-financial write tools gated behind ``--enable-write-tools``.
  - ``set_payout_wallet`` and unrecognized remote tools permanently excluded.
  - Inline ``key`` arguments stripped from tool schemas and refused at runtime.
- Deterministic local JavaScript controller preflight validation + SHA-256
  upload gate for ``upload_version``.
- Keyless ``--probe`` (and ``--validate-starter {armor,sub,air,space}``) mode
  that works with zero LLM or arena API keys.
"""

from __future__ import annotations

import argparse
import asyncio
import copy
import hashlib
import inspect
import ipaddress
import json
import os
import re
import sys
from collections.abc import AsyncIterator, Callable, Mapping, Sequence
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from typing import Any
from urllib.parse import urlsplit

import httpx

DEFAULT_MCP_URL = "https://api.battle.training/mcp"
MAX_CONTROLLER_BYTES = 262_144
VALID_THEATERS: frozenset[str] = frozenset({"armor", "sub", "air", "space"})
THEATER_SCOPED_TOOLS: frozenset[str] = frozenset(
    {"controller_api", "get_starter", "get_rules"}
)

PUBLIC_READ_TOOLS: frozenset[str] = frozenset(
    {
        "get_started",
        "controller_api",
        "get_starter",
        "get_starter_sub",
        "get_rules",
        "get_bot",
        "get_ladder",
        "list_matches",
        "get_match",
        "list_ladders",
        "get_cup",
        "get_live",
    }
)

AUTHENTICATED_READ_TOOLS: frozenset[str] = frozenset({"whoami"})

WRITE_TOOLS: frozenset[str] = frozenset(
    {
        "create_account",
        "create_bot",
        "set_bot_x",
        "set_operator_x",
        "upload_version",
        "enrol_ladder",
        "scrimmage",
    }
)

PERMANENTLY_EXCLUDED_TOOLS: frozenset[str] = frozenset({"set_payout_wallet"})

ALL_KNOWN_TOOLS: frozenset[str] = (
    PUBLIC_READ_TOOLS
    | AUTHENTICATED_READ_TOOLS
    | WRITE_TOOLS
    | PERMANENTLY_EXCLUDED_TOOLS
)

_LOOPBACK_HOSTS: frozenset[str] = frozenset({"localhost", "127.0.0.1", "::1"})
_DISALLOWED_HOST_SUFFIXES: tuple[str, ...] = (
    ".localhost",
    ".local",
    ".localdomain",
    ".internal",
    ".home.arpa",
    ".lan",
)
_DNS_LABEL_RE = re.compile(r"^[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?$")
_CONTROL_OR_SPACE_RE = re.compile(r"[\x00-\x20\x7f]")
_AMBIGUOUS_IPV4_LABEL_RE = re.compile(r"^(?:0x[0-9a-f]+|0[0-7]+|\d+)$", re.IGNORECASE)

_TICK_DECLARATION_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(r"\bfunction\s+tick\s*\("),
    re.compile(r"\b(?:const|let|var)\s+tick\s*="),
    re.compile(r"\bglobalThis\.tick\s*="),
    re.compile(
        r"(?:^|[;,{\s])tick\s*=\s*(?:async\s+)?(?:function\b|\(|[A-Za-z_$][\w$]*\s*=>)"
    ),
    re.compile(
        r"(?:^|[,{\s])tick\s*:\s*(?:async\s+)?(?:function\b|\(|[A-Za-z_$][\w$]*\s*=>)"
    ),
    re.compile(r"(?:^|[;{\s])(?:async\s+)?tick\s*\([^)]*\)\s*\{"),
)

_FORBIDDEN_HOST_APIS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("fetch", re.compile(r"\bfetch\s*\(")),
    ("XMLHttpRequest", re.compile(r"\bXMLHttpRequest\b")),
    ("WebSocket", re.compile(r"\bWebSocket\b")),
    ("require", re.compile(r"\brequire\s*\(")),
    ("dynamic import", re.compile(r"\bimport\s*\(")),
    ("process", re.compile(r"\bprocess\s*\.")),
    ("eval", re.compile(r"\beval\s*\(")),
    ("Function constructor", re.compile(r"\bnew\s+Function\b|\bFunction\s*\(")),
    ("window", re.compile(r"\bwindow\s*\.")),
    ("document", re.compile(r"\bdocument\s*\.")),
    ("child_process", re.compile(r"\bchild_process\b")),
    ("setTimeout", re.compile(r"\bsetTimeout\s*\(")),
    ("setInterval", re.compile(r"\bsetInterval\s*\(")),
)


@dataclass(frozen=True)
class ToolPartition:
    """Result of fail-closed partitioning of remote MCP tools."""

    enabled: tuple[str, ...]
    read_only_enabled: tuple[str, ...]
    write_enabled: tuple[str, ...]
    disabled_write: tuple[str, ...]
    disabled_auth_read: tuple[str, ...]
    permanently_excluded: tuple[str, ...]
    unrecognized: tuple[str, ...]

    @property
    def payout_wallet_blocked(self) -> bool:
        return "set_payout_wallet" not in self.enabled


@dataclass(frozen=True)
class ControllerValidationResult:
    """Outcome of local JavaScript controller preflight validation."""

    ok: bool
    sha256: str
    byte_length: int
    theater: str | None = None
    errors: tuple[str, ...] = ()
    warnings: tuple[str, ...] = ()


@dataclass
class ControllerUploadGate:
    """Requires a controller digest to pass local validation before upload_version."""

    approved_digests: set[str] = field(default_factory=set)

    def validate_and_approve(
        self,
        source: str,
        *,
        theater: str | None = None,
    ) -> ControllerValidationResult:
        result = validate_controller_source(source, theater=theater)
        if result.ok:
            self.approved_digests.add(result.sha256)
        return result

    def require_approved(self, source: str) -> str:
        if not isinstance(source, str):
            raise PermissionError("upload_version requires a string controller source.")
        digest = hashlib.sha256(source.encode("utf-8")).hexdigest()
        if digest not in self.approved_digests:
            raise PermissionError(
                "Refusing upload_version: controller source has not passed local "
                "validate_controller_source() in this session."
            )
        return digest


def _is_raw_or_ambiguous_ip(host: str) -> bool:
    """Return True if host is an IP literal, IPv4-mapped IPv6, or numeric/octal IPv4."""
    stripped = host.strip("[]")
    try:
        ipaddress.ip_address(stripped)
        return True
    except ValueError:
        pass

    # Reject integer, hex, or octal-ambiguous IPv4 forms such as 2130706433, 0x7f000001, 0177.0.0.1.
    labels = stripped.split(".")
    return bool(
        labels and all(_AMBIGUOUS_IPV4_LABEL_RE.match(label) for label in labels)
    )


def validate_mcp_url(url: str, *, allow_insecure_local: bool = False) -> str:
    """Validate a Streamable HTTP MCP URL fail-closed against SSRF and header/URL smuggling.

    By default only public HTTPS hostnames are accepted. Loopback HTTP URLs
    (``localhost``, ``127.0.0.1``, ``[::1]``) are permitted only when
    ``allow_insecure_local=True`` for local testing.
    """
    if not isinstance(url, str) or not url:
        raise ValueError("MCP URL must be a non-empty string.")
    if _CONTROL_OR_SPACE_RE.search(url) or "\\" in url:
        raise ValueError(
            "MCP URL must not contain whitespace, control characters, or backslashes."
        )

    parsed = urlsplit(url)
    scheme = parsed.scheme.lower()
    if (
        parsed.username is not None
        or parsed.password is not None
        or "@" in parsed.netloc
    ):
        raise ValueError("MCP URL must not embed credentials.")
    if parsed.fragment:
        raise ValueError("MCP URL must not contain a fragment.")

    try:
        port = parsed.port
    except ValueError as exc:
        raise ValueError("MCP URL contains an invalid port.") from exc
    if port is not None and not (1 <= port <= 65535):
        raise ValueError("MCP URL port must be between 1 and 65535.")

    host = (parsed.hostname or "").lower()
    if not host:
        raise ValueError("MCP URL must include a hostname.")

    is_loopback = host in _LOOPBACK_HOSTS
    if scheme == "http":
        if not (allow_insecure_local and is_loopback):
            raise ValueError(
                "Insecure http:// MCP URLs are forbidden unless allow_insecure_local=True "
                "and the host is loopback."
            )
        return url

    if scheme != "https":
        raise ValueError(
            f"Unsupported MCP URL scheme {scheme!r}; only https:// is allowed."
        )

    if allow_insecure_local and is_loopback:
        return url

    if is_loopback or _is_raw_or_ambiguous_ip(host):
        raise ValueError(
            f"MCP URL host {host!r} must be a public DNS hostname, not a raw IP or loopback."
        )

    if any(
        host == suffix.lstrip(".") or host.endswith(suffix)
        for suffix in _DISALLOWED_HOST_SUFFIXES
    ):
        raise ValueError(f"MCP URL host {host!r} is a local or internal hostname.")

    if host.endswith(".") or ".." in host or "." not in host:
        raise ValueError(
            f"MCP URL host {host!r} must be a fully-qualified public hostname."
        )

    labels = host.split(".")
    if len(host) > 253 or any(not _DNS_LABEL_RE.match(label) for label in labels):
        raise ValueError(f"MCP URL host {host!r} contains invalid DNS labels.")

    return url


def normalize_api_key(api_key: str | None) -> str | None:
    """Validate optional API key before placing it in an Authorization header."""
    if api_key is None:
        return None
    if not isinstance(api_key, str):
        raise TypeError("BATTLE_TRAINING_API_KEY must be a string.")
    cleaned = api_key.strip()
    if not cleaned:
        return None
    if _CONTROL_OR_SPACE_RE.search(cleaned):
        raise ValueError(
            "BATTLE_TRAINING_API_KEY must not contain whitespace or control characters."
        )
    return cleaned


def build_gptr_mcp_config(
    url: str = DEFAULT_MCP_URL,
    *,
    api_key: str | None = None,
    allow_insecure_local: bool = False,
    server_name: str = "battle_training",
) -> list[dict[str, Any]]:
    """Build a validated GPT Researcher ``mcp_configs`` list for battle.training.

    The returned structure is directly accepted by ``GPTResearcher(mcp_configs=...)``
    and ``gpt_researcher.mcp.client.MCPClientManager``.
    """
    validated_url = validate_mcp_url(url, allow_insecure_local=allow_insecure_local)
    clean_key = normalize_api_key(api_key)
    entry: dict[str, Any] = {
        "name": server_name,
        "connection_url": validated_url,
        "connection_type": "streamable_http",
    }
    if clean_key is not None:
        entry["connection_headers"] = {"Authorization": f"Bearer {clean_key}"}
    return [entry]


def build_streamable_http_client(
    url: str = DEFAULT_MCP_URL,
    *,
    api_key: str | None = None,
    allow_insecure_local: bool = False,
    trust_env: bool = False,
) -> httpx.AsyncClient:
    """Construct a hardened ``httpx.AsyncClient`` for Streamable HTTP MCP requests."""
    validate_mcp_url(url, allow_insecure_local=allow_insecure_local)
    clean_key = normalize_api_key(api_key)
    headers: dict[str, str] = {
        "Accept": "application/json, text/event-stream",
        "User-Agent": "gpt-researcher-battle-training-mcp/0.1",
    }
    if clean_key is not None:
        headers["Authorization"] = f"Bearer {clean_key}"

    return httpx.AsyncClient(
        headers=headers,
        timeout=httpx.Timeout(connect=10.0, read=30.0, write=10.0, pool=10.0),
        follow_redirects=False,
        verify=True,
        trust_env=trust_env,
    )


@asynccontextmanager
async def open_battle_training_session(
    url: str = DEFAULT_MCP_URL,
    *,
    api_key: str | None = None,
    allow_insecure_local: bool = False,
    trust_env: bool = False,
) -> AsyncIterator[Any]:
    """Open an initialized MCP ``ClientSession`` over hardened Streamable HTTP."""
    import mcp.client.streamable_http as streamable_mod
    from mcp import ClientSession

    validated_url = validate_mcp_url(url, allow_insecure_local=allow_insecure_local)
    http_client = build_streamable_http_client(
        validated_url,
        api_key=api_key,
        allow_insecure_local=allow_insecure_local,
        trust_env=trust_env,
    )

    try:
        new_api = getattr(streamable_mod, "streamable_http_client", None)
        if callable(new_api) and "http_client" in inspect.signature(new_api).parameters:
            transport_cm = new_api(validated_url, http_client=http_client)
        else:
            legacy_api = streamable_mod.streamablehttp_client
            headers = dict(http_client.headers)
            transport_cm = legacy_api(
                validated_url,
                headers=headers,
                timeout=30.0,
                sse_read_timeout=30.0,
                httpx_client_factory=lambda **_: http_client,
            )

        async with transport_cm as streams:
            read_stream, write_stream = streams[0], streams[1]
            async with ClientSession(read_stream, write_stream) as session:
                await session.initialize()
                yield session
    finally:
        await http_client.aclose()


def _extract_tool_name(tool: Any) -> str:
    if isinstance(tool, str):
        return tool
    if isinstance(tool, Mapping) and isinstance(tool.get("name"), str):
        return tool["name"]
    name = getattr(tool, "name", None)
    if isinstance(name, str):
        return name
    raise TypeError(f"Unsupported tool representation: {type(tool).__name__}")


def classify_arena_tools(
    tools: Sequence[Any],
    *,
    has_api_key: bool = False,
    enable_write_tools: bool = False,
) -> ToolPartition:
    """Partition remote tools fail-closed into read-only, opt-in write, excluded, and unrecognized."""
    read_only_enabled: list[str] = []
    write_enabled: list[str] = []
    disabled_write: list[str] = []
    disabled_auth_read: list[str] = []
    permanently_excluded: list[str] = []
    unrecognized: list[str] = []

    seen: set[str] = set()
    for tool in tools:
        name = _extract_tool_name(tool)
        if name in seen:
            continue
        seen.add(name)

        if name in PERMANENTLY_EXCLUDED_TOOLS:
            permanently_excluded.append(name)
        elif name in PUBLIC_READ_TOOLS:
            read_only_enabled.append(name)
        elif name in AUTHENTICATED_READ_TOOLS:
            if has_api_key:
                read_only_enabled.append(name)
            else:
                disabled_auth_read.append(name)
        elif name in WRITE_TOOLS:
            if enable_write_tools and has_api_key:
                write_enabled.append(name)
            else:
                disabled_write.append(name)
        else:
            unrecognized.append(name)

    enabled = tuple(read_only_enabled + write_enabled)
    return ToolPartition(
        enabled=enabled,
        read_only_enabled=tuple(read_only_enabled),
        write_enabled=tuple(write_enabled),
        disabled_write=tuple(disabled_write),
        disabled_auth_read=tuple(disabled_auth_read),
        permanently_excluded=tuple(permanently_excluded),
        unrecognized=tuple(unrecognized),
    )


def strip_key_from_mcp_tool(tool: Any) -> dict[str, Any]:
    """Return a sanitized dict copy of an MCP tool definition with ``key`` removed from its schema."""
    if isinstance(tool, Mapping):
        data = copy.deepcopy(dict(tool))
    elif hasattr(tool, "model_dump"):
        data = copy.deepcopy(tool.model_dump(by_alias=True))
    else:
        schema = getattr(tool, "inputSchema", None)
        if schema is None:
            schema = getattr(tool, "input_schema", None)
        data = {
            "name": _extract_tool_name(tool),
            "description": getattr(tool, "description", "") or "",
            "inputSchema": copy.deepcopy(schema) if isinstance(schema, Mapping) else {},
        }

    for schema_key in ("inputSchema", "input_schema"):
        schema_obj = data.get(schema_key)
        if isinstance(schema_obj, dict):
            props = schema_obj.get("properties")
            if isinstance(props, dict):
                props.pop("key", None)
            req = schema_obj.get("required")
            if isinstance(req, list):
                schema_obj["required"] = [item for item in req if item != "key"]

    return data


def reject_inline_key_arg(tool_name: str, arguments: Mapping[str, Any] | None) -> None:
    """Refuse inline ``key`` arguments so credentials travel only via Authorization: Bearer."""
    if arguments and "key" in arguments:
        raise PermissionError(
            f"Refusing inline 'key' argument on tool {tool_name!r}; configure "
            "BATTLE_TRAINING_API_KEY via the Authorization: Bearer header instead."
        )


def filter_langchain_tools(
    tools: Sequence[Any],
    *,
    has_api_key: bool = False,
    enable_write_tools: bool = False,
    upload_gate: ControllerUploadGate | None = None,
    default_theater: str | None = None,
) -> tuple[list[Any], ToolPartition]:
    """Filter and harden LangChain/MCP tools for GPT Researcher's MCPResearchSkill."""
    if default_theater is not None and default_theater not in VALID_THEATERS:
        raise ValueError(
            f"Unsupported theater {default_theater!r}; choose from {sorted(VALID_THEATERS)}."
        )

    partition = classify_arena_tools(
        tools,
        has_api_key=has_api_key,
        enable_write_tools=enable_write_tools,
    )
    allowed_set = set(partition.enabled)
    gate = upload_gate or ControllerUploadGate()
    filtered: list[Any] = []

    for tool in tools:
        name = _extract_tool_name(tool)
        if name not in allowed_set:
            continue
        filtered.append(
            _HardenedToolProxy(
                tool,
                upload_gate=gate if name == "upload_version" else None,
                default_theater=default_theater
                if name in THEATER_SCOPED_TOOLS
                else None,
            )
        )

    return filtered, partition


class _HardenedToolProxy:
    """Proxy around a LangChain/callable MCP tool enforcing fail-closed runtime guards."""

    def __init__(
        self,
        inner: Any,
        *,
        upload_gate: ControllerUploadGate | None = None,
        default_theater: str | None = None,
    ) -> None:
        self._inner = inner
        self._upload_gate = upload_gate
        self._default_theater = default_theater
        self.name = _extract_tool_name(inner)
        self.description = getattr(inner, "description", "") or ""
        raw_schema = getattr(inner, "args_schema", None)
        if isinstance(raw_schema, dict):
            sanitized = copy.deepcopy(raw_schema)
            props = sanitized.get("properties")
            if isinstance(props, dict):
                props.pop("key", None)
            req = sanitized.get("required")
            if isinstance(req, list):
                sanitized["required"] = [item for item in req if item != "key"]
            self.args_schema = sanitized
        else:
            self.args_schema = raw_schema

    def _prepare_args(self, tool_input: Any) -> Any:
        if isinstance(tool_input, Mapping):
            reject_inline_key_arg(self.name, tool_input)
            prepared = dict(tool_input)
            if self._default_theater is not None and "theater" not in prepared:
                prepared["theater"] = self._default_theater
            if self._upload_gate is not None:
                self._upload_gate.require_approved(prepared.get("source", ""))
            return prepared
        if self._upload_gate is not None:
            raise PermissionError(
                "upload_version requires a mapping containing validated 'source'."
            )
        return tool_input

    async def ainvoke(self, tool_input: Any, *args: Any, **kwargs: Any) -> Any:
        prepared = self._prepare_args(tool_input)
        if hasattr(self._inner, "ainvoke"):
            return await self._inner.ainvoke(prepared, *args, **kwargs)
        if hasattr(self._inner, "invoke"):
            return self._inner.invoke(prepared, *args, **kwargs)
        result = self._inner(prepared)
        return await result if inspect.isawaitable(result) else result

    def invoke(self, tool_input: Any, *args: Any, **kwargs: Any) -> Any:
        prepared = self._prepare_args(tool_input)
        if hasattr(self._inner, "invoke"):
            return self._inner.invoke(prepared, *args, **kwargs)
        return self._inner(prepared)


def strip_js_comments_and_strings(source: str) -> str:
    """Strip JS comments and string/template text while preserving executable code & ${...}."""
    out: list[str] = []
    i = 0
    n = len(source)
    template_expr_depths: list[int] = []

    while i < n:
        ch = source[i]
        nxt = source[i + 1] if i + 1 < n else ""

        # Line comment
        if ch == "/" and nxt == "/":
            i += 2
            while i < n and source[i] != "\n":
                i += 1
            out.append(" ")
            continue

        # Block comment
        if ch == "/" and nxt == "*":
            i += 2
            while i + 1 < n and not (source[i] == "*" and source[i + 1] == "/"):
                i += 1
            i = min(n, i + 2)
            out.append(" ")
            continue

        # Single- or double-quoted string literal
        if ch in ("'", '"'):
            quote = ch
            i += 1
            while i < n:
                c = source[i]
                if c == "\\":
                    i += 2
                    continue
                if c == quote:
                    i += 1
                    break
                i += 1
            out.append(" ")
            continue

        # Template literal start
        if ch == "`":
            i = _consume_template_segment(source, i + 1, out, template_expr_depths)
            continue

        # Track braces inside active template literal ${...} expressions
        if template_expr_depths:
            if ch == "{":
                template_expr_depths[-1] += 1
                out.append(ch)
                i += 1
                continue
            if ch == "}":
                template_expr_depths[-1] -= 1
                if template_expr_depths[-1] == 0:
                    template_expr_depths.pop()
                    out.append(" ")
                    i = _consume_template_segment(
                        source, i + 1, out, template_expr_depths
                    )
                    continue
                out.append(ch)
                i += 1
                continue

        out.append(ch)
        i += 1

    return "".join(out)


def _consume_template_segment(
    source: str,
    start: int,
    out: list[str],
    template_expr_depths: list[int],
) -> int:
    """Consume template-literal text until closing backtick or ``${`` interpolation."""
    i = start
    n = len(source)
    while i < n:
        c = source[i]
        if c == "\\":
            i += 2
            continue
        if c == "`":
            out.append(" ")
            return i + 1
        if c == "$" and i + 1 < n and source[i + 1] == "{":
            template_expr_depths.append(1)
            out.append(" ")
            return i + 2
        i += 1
    out.append(" ")
    return n


def validate_controller_source(
    source: str,
    *,
    theater: str | None = None,
) -> ControllerValidationResult:
    """Validate a JavaScript battle.training controller locally before upload."""
    if theater is not None and theater not in VALID_THEATERS:
        raise ValueError(
            f"Unsupported theater {theater!r}; choose from {sorted(VALID_THEATERS)}."
        )

    if not isinstance(source, str):
        return ControllerValidationResult(
            ok=False,
            sha256="",
            byte_length=0,
            theater=theater,
            errors=("Controller source must be a UTF-8 string.",),
        )

    encoded = source.encode("utf-8")
    digest = hashlib.sha256(encoded).hexdigest()
    byte_length = len(encoded)
    errors: list[str] = []
    warnings: list[str] = []

    if byte_length == 0 or not source.strip():
        errors.append("Controller source is empty.")
    if byte_length > MAX_CONTROLLER_BYTES:
        errors.append(
            f"Controller source is {byte_length} bytes, exceeding the {MAX_CONTROLLER_BYTES}-byte limit."
        )

    stripped = strip_js_comments_and_strings(source)

    if byte_length > 0 and not any(
        pattern.search(stripped) for pattern in _TICK_DECLARATION_PATTERNS
    ):
        errors.append("Controller source must define a tick(...) handler.")

    for label, pattern in _FORBIDDEN_HOST_APIS:
        if pattern.search(stripped):
            errors.append(
                f"Forbidden host/sandbox API referenced in executable code: {label}."
            )

    if theater == "armor" and "terrainSpeed" not in stripped:
        warnings.append(
            "Season 3 Armor controllers should check h.rules.terrainSpeed[terrainClass] "
            "instead of hardcoding impassable terrain IDs."
        )

    return ControllerValidationResult(
        ok=len(errors) == 0,
        sha256=digest,
        byte_length=byte_length,
        theater=theater,
        errors=tuple(errors),
        warnings=tuple(warnings),
    )


def _extract_tool_text(call_result: Any) -> str:
    content = getattr(call_result, "content", None)
    if content is None and isinstance(call_result, Mapping):
        content = call_result.get("content")
    if isinstance(content, list):
        parts: list[str] = []
        for item in content:
            text = getattr(item, "text", None)
            if text is None and isinstance(item, Mapping):
                text = item.get("text")
            if isinstance(text, str):
                parts.append(text)
        return "\n".join(parts)
    return str(call_result)


async def probe_battle_training(
    url: str = DEFAULT_MCP_URL,
    *,
    api_key: str | None = None,
    enable_write_tools: bool = False,
    validate_starter_theater: str | None = None,
    allow_insecure_local: bool = False,
    trust_env: bool = False,
    session_factory: Callable[..., Any] | None = None,
) -> dict[str, Any]:
    """Run a keyless Streamable HTTP probe against battle.training and audit tool partitioning."""
    if (
        validate_starter_theater is not None
        and validate_starter_theater not in VALID_THEATERS
    ):
        raise ValueError(
            f"Unsupported theater {validate_starter_theater!r}; choose from {sorted(VALID_THEATERS)}."
        )

    validated_url = validate_mcp_url(url, allow_insecure_local=allow_insecure_local)
    clean_key = normalize_api_key(api_key)
    factory = session_factory or open_battle_training_session

    async with factory(
        validated_url,
        api_key=clean_key,
        allow_insecure_local=allow_insecure_local,
        trust_env=trust_env,
    ) as session:
        listed = await session.list_tools()
        raw_tools = getattr(listed, "tools", listed)
        partition = classify_arena_tools(
            raw_tools,
            has_api_key=clean_key is not None,
            enable_write_tools=enable_write_tools,
        )
        sanitized_schemas = [strip_key_from_mcp_tool(t) for t in raw_tools]
        key_param_exposed = any(
            "key" in (schema.get("inputSchema", {}).get("properties") or {})
            or "key" in (schema.get("input_schema", {}).get("properties") or {})
            for schema in sanitized_schemas
        )

        report: dict[str, Any] = {
            "url": validated_url,
            "total_tools": len(raw_tools),
            "enabled_count": len(partition.enabled),
            "enabled_tools": list(partition.enabled),
            "read_only_enabled": list(partition.read_only_enabled),
            "write_enabled": list(partition.write_enabled),
            "disabled_write": list(partition.disabled_write),
            "disabled_auth_read": list(partition.disabled_auth_read),
            "permanently_excluded": list(partition.permanently_excluded),
            "unrecognized": list(partition.unrecognized),
            "payout_wallet_blocked": partition.payout_wallet_blocked,
            "key_param_exposed": key_param_exposed,
        }

        if validate_starter_theater is not None:
            starter_call = await session.call_tool(
                "get_starter",
                {"theater": validate_starter_theater},
            )
            starter_source = _extract_tool_text(starter_call)
            validation = validate_controller_source(
                starter_source,
                theater=validate_starter_theater,
            )
            report["starter_validation"] = {
                "theater": validate_starter_theater,
                "ok": validation.ok,
                "byte_length": validation.byte_length,
                "sha256": validation.sha256,
                "errors": list(validation.errors),
                "warnings": list(validation.warnings),
            }

        return report


async def run_battle_training_research(
    query: str,
    *,
    url: str = DEFAULT_MCP_URL,
    api_key: str | None = None,
    theater: str | None = None,
    enable_write_tools: bool = False,
    report_type: str = "research_report",
    allow_insecure_local: bool = False,
    researcher_cls: type[Any] | None = None,
) -> dict[str, Any]:
    """Run GPT Researcher against battle.training with fail-closed MCP tool partitioning."""
    if not isinstance(query, str) or not query.strip():
        raise ValueError("Research query must be a non-empty string.")
    if theater is not None and theater not in VALID_THEATERS:
        raise ValueError(
            f"Unsupported theater {theater!r}; choose from {sorted(VALID_THEATERS)}."
        )

    clean_key = normalize_api_key(api_key)
    mcp_configs = build_gptr_mcp_config(
        url,
        api_key=clean_key,
        allow_insecure_local=allow_insecure_local,
    )

    from gpt_researcher.mcp.client import MCPClientManager

    # Verify config conversion cleanly matches GPT Researcher's Streamable HTTP contract.
    converted = MCPClientManager(mcp_configs).convert_configs_to_langchain_format()
    if converted["battle_training"]["transport"] != "streamable_http":
        raise RuntimeError("Expected streamable_http transport from MCPClientManager.")

    cls = researcher_cls
    if cls is None:
        from gpt_researcher import GPTResearcher

        cls = GPTResearcher

    previous_retriever = os.environ.get("RETRIEVER")
    os.environ["RETRIEVER"] = "mcp"
    try:
        researcher = cls(
            query=query,
            report_type=report_type,
            mcp_configs=mcp_configs,
        )

        # If the researcher exposes an MCPClientManager, enforce least-privilege tool filtering.
        manager = getattr(researcher, "mcp_client_manager", None)
        if manager is not None and hasattr(manager, "get_all_tools"):
            original_get_all_tools = manager.get_all_tools
            upload_gate = ControllerUploadGate()

            async def _filtered_get_all_tools() -> list[Any]:
                raw = await original_get_all_tools()
                filtered, _ = filter_langchain_tools(
                    raw,
                    has_api_key=clean_key is not None,
                    enable_write_tools=enable_write_tools,
                    upload_gate=upload_gate,
                    default_theater=theater,
                )
                return filtered

            manager.get_all_tools = _filtered_get_all_tools

        await researcher.conduct_research()
        report = await researcher.write_report()
        return {
            "query": query,
            "mcp_configs": [
                {
                    "name": cfg["name"],
                    "connection_url": cfg["connection_url"],
                    "connection_type": cfg["connection_type"],
                    "authenticated": "connection_headers" in cfg,
                }
                for cfg in mcp_configs
            ],
            "report": report,
        }
    finally:
        if previous_retriever is None:
            os.environ.pop("RETRIEVER", None)
        else:
            os.environ["RETRIEVER"] = previous_retriever


def build_arg_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Fail-closed Streamable HTTP MCP example for battle.training and GPT Researcher."
    )
    parser.add_argument(
        "--url",
        default=DEFAULT_MCP_URL,
        help=f"Streamable HTTP MCP endpoint URL (default: {DEFAULT_MCP_URL}).",
    )
    parser.add_argument(
        "--probe",
        action="store_true",
        help="Run a keyless Streamable HTTP probe to list & verify fail-closed tool partitioning.",
    )
    parser.add_argument(
        "--validate-starter",
        choices=sorted(VALID_THEATERS),
        default=None,
        help="During --probe, fetch and locally validate the official starter for this theater.",
    )
    parser.add_argument(
        "--theater",
        choices=sorted(VALID_THEATERS),
        default=None,
        help="Optional default theater (armor, sub, air, space) for research mode.",
    )
    parser.add_argument(
        "--query",
        default=None,
        help="Research query to execute with GPTResearcher over MCP (requires LLM credentials).",
    )
    parser.add_argument(
        "--enable-write-tools",
        action="store_true",
        help="Opt in to non-financial write tools when BATTLE_TRAINING_API_KEY is set.",
    )
    parser.add_argument(
        "--trust-env",
        action="store_true",
        help="Allow httpx to honor HTTP_PROXY/HTTPS_PROXY environment variables.",
    )
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    args = build_arg_parser().parse_args(argv)
    api_key = os.getenv("BATTLE_TRAINING_API_KEY")

    if args.probe or not args.query:
        result = asyncio.run(
            probe_battle_training(
                args.url,
                api_key=api_key,
                enable_write_tools=args.enable_write_tools,
                validate_starter_theater=args.validate_starter,
                trust_env=args.trust_env,
            )
        )
        print(json.dumps(result, indent=2))
        return 0

    result = asyncio.run(
        run_battle_training_research(
            args.query,
            url=args.url,
            api_key=api_key,
            theater=args.theater,
            enable_write_tools=args.enable_write_tools,
        )
    )
    print(result["report"])
    return 0


if __name__ == "__main__":
    sys.exit(main())
