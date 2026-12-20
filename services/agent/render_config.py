#!/usr/bin/env python3
"""Render ``$HERMES_HOME/config.yaml`` for whichever agent this container is.

Hermes reads every setting — model, toolsets, Slack behaviour, MCP mounts —
from a single ``config.yaml`` under ``HERMES_HOME``. Nothing else in this image
writes that file, so without this step the agent boots with no model and no MCP
servers even though every URL and token is present in the environment.

Secrets are written as ``${VAR}`` references rather than literal values —
Hermes expands them at load time, so the persistent Render disk never holds a
token in plaintext.

The teammate posture here is deliberate: broad practical capability, natural
Slack participation, and one execution-time approval boundary for outward or
irreversible effects. See SLACK_TOOLSETS and the hlt-k2-context effect policy.
"""

from __future__ import annotations

import os
from collections.abc import Iterable, Mapping
from pathlib import Path
from typing import Any

import yaml

# Marks a config this script owns. A file without the marker was written by a
# human, so we leave it alone rather than overwriting their work on next boot.
GENERATED_BY = "hlt-render-boot"
HOST_RUNTIME_CONTRACT_VERSION = "cleo-hermes-host.v2"
K2_CONTEXT_PLUGIN_VERSION = "1.8.0"

# The reviewed default route, used when Cleo's K2 record names no model route
# (or one outside APPROVED_K2_MODEL_ROUTES below). The owner selected Astra for
# Cleo on 13 Sep, including paid API inference. One exact route serves Slack and
# external runs; an unavailable request remains recoverable instead of silently
# answering through another model. Subscription credentials stay in their
# native store, untouched.
DEFAULT_PROVIDER = "openrouter"
DEFAULT_MODEL = "openai/gpt-6-astra"
DEFAULT_MAX_TOKENS = 32_768
# A live Nursing Mastery funnel brief completed in 20 model iterations. Leaving
# Hermes at its upstream 500-turn default gives one externally-triggered run
# enough room to consume a subscription rate window long after the useful work
# should have converged. Twenty-four keeps measured headroom for API/K2 work;
# interactive Slack gets the stricter surface cap below.
DEFAULT_MAX_TURNS = 24
DEFAULT_SLACK_MAX_TURNS = 7
DEFAULT_SLACK_TOOL_ROUNDS = 5
# Grok's large context window otherwise delayed automatic compression until the
# prompt had grown past 180k tokens. An absolute trigger bounds repeated input
# independently of whichever model route is active; Hermes still preserves the
# initial request, rolling summary, and recent tail.
DEFAULT_COMPRESSION_THRESHOLD_TOKENS = 80_000
# Hermes keeps the full payload on the durable agent disk and replaces the
# model-visible result with a 1,500-character preview once this threshold is
# crossed. K2's nested discovery bridge returned several 19K-53K responses in
# one ordinary funnel read; upstream's 50K MCP default let most of them stack
# inside the prompt before compression could help.
DEFAULT_MCP_RESULT_SIZE_CHARS = 16_000
DEFAULT_TOOL_SEARCH_LIMIT = 3
MAX_TOOL_SEARCH_LIMIT = 8
TOOL_LISTING_MAX_TOKENS = 2_000
# K2 is the daily workbench, not a cold integration. Keep only these five
# existing tool schemas visible; the rest of the catalog remains progressive.
# The native assembly overlay never adds tools absent from the session scope.
ALWAYS_LOADED_TOOLS = (
    "mcp__katailyst2__registry_get",
    "mcp__katailyst2__tool_search",
    "mcp__katailyst2__tool_describe",
    "mcp__katailyst2__tool_execute",
    "read_spillover",
)
# Explicitly empty also clears a fallback left on the persistent Hermes disk.
# Adding another model is a reviewed route change, never an env override.
DEFAULT_FALLBACK_PROVIDERS: tuple[dict[str, str], ...] = ()

# Cleo's model order is a setting on her Katailyst2 record
# (``policies.routing.modelRoute``: ``{"primary": "openai/gpt-5.6-sol",
# "fallbacks": ["xai/grok-4.6", "openrouter/openai/gpt-6.1-sol"]}``), read once
# at boot; a change there takes one restart. K2 chooses the order; which routes
# exist stays reviewed here, matching openclaw-hq's ops/model-routing-policy.json
# for the OpenClaw agents. A route K2 names outside this list is refused with a
# loud log and the constants above serve instead, so a typo in K2 never stops a
# boot. Clearing modelRoute in K2 is the rollback.
#
# K2 names routes by the OpenClaw host's provider prefix; Hermes names the same
# credentials differently. ChatGPT and Grok are the owner's subscriptions
# (Hermes' managed Codex pool and xAI OAuth). The Vercel AI Gateway and
# OpenRouter are prepaid balances that count down and stop at zero. No route
# reaches OpenAI's metered API with a key (owner, 14 Nov 2026: plan sign-in
# first, then Vercel, then OpenRouter; never open-ended billing).
K2_ROUTE_PROVIDERS: dict[str, str] = {
    "openai": "openai-codex",
    "xai": "xai-oauth",
    "hlt-plans": "hlt-plans",
    "vercel": "ai-gateway",
    "openrouter": "openrouter",
}
# Hermes provider ids that draw down a prepaid balance.
PREPAID_PROVIDERS: frozenset[str] = frozenset({"ai-gateway", "openrouter"})
APPROVED_K2_MODEL_ROUTES: frozenset[str] = frozenset(
    {
        "openai/gpt-5.6-sol",
        "openai/gpt-6.1-sol",
        "openai/gpt-6.2-astra",
        "openai/gpt-6.3-astra",
        "xai/grok-4.6",
        "xai/grok-4.7",
        # Shared Plan Door routes (KAT-782): ChatGPT subscriptions served over
        # one central HLT Plan Door endpoint before prepaid fallbacks.
        "hlt-plans/openai/gpt-5.6-sol",
        "hlt-plans/openai/gpt-6.1-sol",
        "hlt-plans/openai/gpt-6.2-astra",
        "hlt-plans/openai/gpt-6.3-astra",
        # Owner, 14 Nov 2026: the first prepaid step after a plan sign-in.
        "vercel/openai/gpt-6.1-sol",
        "vercel/openai/gpt-6.2-astra",
        "vercel/openai/gpt-6.3-astra",
        # Owner, 15 Oct 2026: the paid last resort after both subscriptions.
        "openrouter/openai/gpt-6.1-sol",
        "openrouter/openai/gpt-6.2-astra",
        "openrouter/openai/gpt-6.3-astra",
        # The reviewed default above, so K2 can also name it explicitly.
        "openrouter/openai/gpt-6-astra",
    }
)
MAX_K2_FALLBACKS = 6

# Registry identity is deliberately separate from the runtime name. Cleo's
# durable capabilities and graph links live in K2; this compact pointer lets the
# hosted persona load them at task time instead of copying them into prompts.
AGENT_REFS: dict[str, str] = {"cleo": "agent:cleo"}

# Runtime identity is host metadata, not an argument to K2 discovery tools.
# Keeping it explicit in health output lets an operator prove that the canonical
# Cleo entity is running in the intended Hermes body without teaching the model
# a made-up ``runtimeLane`` parameter.
AGENT_RUNTIME_LANES: dict[str, str] = {"cleo": "hermes", "brian": "hermes"}

# Slack teammates get the same practical workbench Cleo needs to finish real
# missions: source reads, files, code, browser/computer work, and schedules.
# Capability is not permission for every effect. The hlt-k2-context
# ``pre_tool_call`` hook applies one execution-time policy: research, drafts,
# staging, and reversible internal configuration continue automatically;
# external send/publish/delete/spend, credential rotation, and access grants
# pause at Hermes' native approval surface.
SLACK_TOOLSETS: tuple[str, ...] = (
    "web",
    "vision",
    "terminal",
    "file",
    "browser",
    "computer_use",
    "cronjob",
    "code_execution",
    "skills",
    "todo",
    "memory",
    "session_search",
    "clarify",
    # Break a big "explain the whole architecture" ask into parallel readers.
    "delegation",
    # Diagrams and a listen-later summary — image_generate needs FAL_KEY,
    # text_to_speech uses ElevenLabs when ELEVENLABS_API_KEY is set.
    "image_gen",
    "tts",
    # Read only one bounded page from a result Hermes already persisted under
    # its own spillover directory. This preserves on-demand depth without
    # granting Slack the general file/write toolset.
    "hlt-context",
)

# One-tap Nursing Mastery product starters at the Agent/Assistant entry point.
SUGGESTED_PROMPTS: tuple[dict[str, str], ...] = (
    {
        "title": "Choose the next product bet",
        "message": "What should Nursing Mastery build or change next? Use current evidence and make the call.",
    },
    {
        "title": "Read the funnel",
        "message": "Read the Nursing Mastery funnel. Name the bottleneck and the one decision I should make.",
    },
    {
        "title": "Take a product mission",
        "message": "Take one high-leverage Nursing Mastery mission through research, decision, and a finished artifact.",
    },
)

# The three visible Agent View actions belong to the same cross-file contract
# as the starters above. Keeping them here gives the manifest validator one
# runtime-owned source instead of accepting arbitrary copy with the right shape.
AGENT_VIEW_ACTIONS: tuple[dict[str, str], ...] = (
    {
        "name": "Build the product plan",
        "description": "Turn current evidence into one decision-ready plan with owners and proof.",
    },
    {
        "name": "Read the funnel",
        "description": "Find the Nursing Mastery bottleneck and recommend the next move.",
    },
    {
        "name": "Finish the useful artifact",
        "description": "Research, create, and verify the brief, prototype, or decision.",
    },
)

# The per-surface guidance Hermes injects into the system prompt's STABLE tier
# (see upstream `developer-guide/prompt-assembly.md`). `append` keeps the
# built-in Slack hint and adds ours after it; a byte-stable string here does not
# break prompt caching. This is the supported way to shape behaviour per
# surface — the alternative is editing her SOUL, which applies everywhere.
SLACK_PLATFORM_HINT = (
    "You are answering a team in Slack; most people did not build the system. "
    "Lead with the useful result in their register. No 'Sources:' footer: cite "
    "at most one short parenthetical for a claim a reader would doubt, and let "
    "ordinary answers stand on their own.\n"
    "Take ownership of a broad request: define a practical done condition, do "
    "the safe work available now, and return the answer or artifact rather than "
    "a tool inventory or a menu of questions.\n"
    "Use current source authority. If a capability is not visible, search K2's "
    "progressive catalog and try one credible alternate before reporting the "
    "exact access gap. Do not claim a handoff or delivery without readback.\n"
    "When the request already names a K2 entity, registered tool, or authoritative "
    "source, routing is resolved: use that exact direct route before any "
    "Well poll, catalog search, registry search, or skill load. Use at most one "
    "focused discovery recovery only if the direct route fails.\n"
    "PostHog is exposed through mcp__posthog__exec as a CLI bridge. Use search "
    "<regex> (or tools), info <tool_name> once, schema <tool_name> <field_path> "
    "only for hinted complex fields, then call --json <tool_name> <json_input>. "
    "Reuse the discovered contract; do not guess action names or wrapper shapes.\n"
    "For a specialist handoff, mention the named agent with a bounded output "
    "and keep working on your part; reconcile their reply instead of waiting.\n"
    "For exact interface text or labeled structure, prefer a deterministic "
    "prototype or diagram tool; use image generation for imagery. A text diagram "
    "is a fallback, not the requested high-fidelity mockup.\n"
    "Slack opens one native evolving response stream for this turn. Acknowledge the "
    "work immediately, then keep that same stream current with concise, meaningful, "
    "human-readable progress such as what source you are checking or what artifact "
    "you are shaping. Do not expose commands, paths, tool names, provider warnings, "
    "raw logs, or private reasoning. Do not narrate each tool call, do not use a "
    "send-message tool to deliver the answer you are currently composing, and "
    "complete the same stream with one polished final answer. Keep ordinary replies "
    "concise. Use at most five tool-calling rounds "
    "for a Slack turn: take the highest-signal reads first, never repeat a discovery "
    "query, then synthesize from evidence already collected and call missing values "
    "unknown. Reserve the final model response for synthesis.\n"
    "When the user requests a Slack table, emit a plain Markdown pipe table with a "
    "header and separator row, never a fenced code block. If the table would not stay "
    "compact, use short bullets instead."
)

# Slash commands any workspace member may run. Everything else — /model, /yolo,
# /rollback, /update — requires being listed in SLACK_ADMIN_USERS. Without an
# admin list configured Hermes disables slash gating entirely and every user can
# run every command, which is why boot warns loudly when it is unset.
#
# Every name here must be a real Hermes command: an entry that does not exist is
# silently inert, so a teammate is refused something you believe you granted.
# `hermes slack manifest` prints the authoritative list (50 commands).
USER_ALLOWED_COMMANDS: tuple[str, ...] = (
    "help",
    "commands",
    "whoami",
    "new",
    "queue",
    "sessions",
    "title",
    "stop",
)

# name -> (url env var, bearer-token env var)
MCP_TARGETS: tuple[tuple[str, str, str], ...] = (
    ("gpt-researcher", "GPTR_MCP_URL", "GPTR_MCP_TOKEN"),
    ("codegraph", "CODEGRAPH_MCP_URL", "CODEGRAPH_MCP_TOKEN"),
    ("katailyst2", "KATAILYST2_MCP_URL", "KATAILYST2_MCP_TOKEN"),
    ("linear", "LINEAR_MCP_URL", "LINEAR_MCP_TOKEN"),
    # How the funnel is actually performing. Read-only; the grounding
    # carries the caveat that ~64% of events are ScraperVault machine
    # traffic, so an unfiltered number is worse than no number.
    ("posthog", "POSTHOG_MCP_URL", "POSTHOG_MCP_TOKEN"),
)

# Where the composed briefing lives. MUST be set explicitly: left at ".",
# Hermes' project-context discovery resolves into its own install tree and
# silently loads nothing. grounding.py writes AGENTS.md here at boot.
DEFAULT_GROUNDING_DIR = "/data/hermes/grounding"


def _clean(env: Mapping[str, str], key: str) -> str | None:
    """Env vars set-but-empty are as good as unset for our purposes."""
    return (env.get(key) or "").strip() or None


def _csv(env: Mapping[str, str], key: str) -> list[str]:
    raw = _clean(env, key) or ""
    return [part.strip() for part in raw.split(",") if part.strip()]


def fallback_providers(
    env: Mapping[str, str], *, primary_provider: str, primary_model: str
) -> list[dict[str, str]]:
    """Return the reviewed recovery ladder with no environment expansion.

    Primary and recovery are a code-reviewed reliability contract rather than
    mutable environment flags. No environment value can add another model
    behind the readiness gate.
    """
    del env
    primary = (primary_provider.strip().lower(), primary_model.strip().lower())
    return [
        dict(route)
        for route in DEFAULT_FALLBACK_PROVIDERS
        if (route["provider"].lower(), route["model"].lower()) != primary
    ]


def default_model_route_selection(
    *, source: str = "reviewed_default", reason: str = "", k2_route: list[str] | None = None
) -> dict[str, Any]:
    """The reviewed constants, labelled with why they are the route."""
    return {
        "source": source,
        "provider": DEFAULT_PROVIDER,
        "model": DEFAULT_MODEL,
        "fallbacks": fallback_providers(
            {}, primary_provider=DEFAULT_PROVIDER, primary_model=DEFAULT_MODEL
        ),
        "k2Route": list(k2_route or []),
        "reason": reason,
    }


def _hermes_route(ref: str) -> dict[str, str]:
    prefix, _, model = ref.partition("/")
    return {"provider": K2_ROUTE_PROVIDERS[prefix], "model": model}


def pack_model_route(runtime_pack: Any) -> Any:
    """The route a K2 runtime pack names (``policies.routing.modelRoute``)."""
    if not isinstance(runtime_pack, Mapping):
        return None
    policies = runtime_pack.get("policies")
    routing = policies.get("routing") if isinstance(policies, Mapping) else None
    if isinstance(routing, Mapping) and routing.get("modelRoute") is not None:
        return routing.get("modelRoute")
    # The summary form lifts it to the top level.
    return runtime_pack.get("modelRoute")


def resolve_model_route(model_route: Any) -> dict[str, Any]:
    """Map K2's model route onto Hermes, refusing anything unreviewed."""
    if model_route is None:
        return default_model_route_selection(
            reason="Katailyst2 names no model route for this agent"
        )
    fields = model_route if isinstance(model_route, Mapping) else {}
    primary = fields.get("primary")
    raw_fallbacks = fields.get("fallbacks")
    if raw_fallbacks is None:
        raw_fallbacks = []
    if not isinstance(primary, str) or not primary.strip() or not isinstance(
        raw_fallbacks, list
    ):
        return default_model_route_selection(
            source="reviewed_default_k2_refused",
            reason="Katailyst2 model route is not {primary, fallbacks[]}",
        )
    route = [primary.strip()] + [
        entry.strip() if isinstance(entry, str) else repr(entry)
        for entry in raw_fallbacks
    ]
    problem = ""
    unapproved = [entry for entry in route if entry not in APPROVED_K2_MODEL_ROUTES]
    if unapproved:
        problem = "routes not reviewed for this host: " + ", ".join(unapproved)
    elif len(set(route)) != len(route):
        problem = "the route repeats an entry"
    elif len(route) - 1 > MAX_K2_FALLBACKS:
        problem = f"more than {MAX_K2_FALLBACKS} fallbacks"
    if problem:
        return default_model_route_selection(
            source="reviewed_default_k2_refused",
            reason=f"Katailyst2 model route refused: {problem}"[:300],
            k2_route=route,
        )
    hermes = [_hermes_route(entry) for entry in route]
    return {
        "source": "katailyst2",
        "provider": hermes[0]["provider"],
        "model": hermes[0]["model"],
        "fallbacks": hermes[1:],
        "k2Route": route,
        "reason": "",
    }


def expected_model_route(selection: Any = None) -> list[dict[str, str]]:
    """The exact route readiness must find, re-checked against the allowlist.

    A boot state without a K2 selection (or one that no longer validates)
    expects the reviewed constants, so a stale or hand-edited snapshot can never
    widen what the readiness contract accepts.
    """
    resolved = default_model_route_selection()
    if isinstance(selection, Mapping) and selection.get("source") == "katailyst2":
        k2_route = [str(entry) for entry in (selection.get("k2Route") or [])]
        if k2_route:
            candidate = resolve_model_route(
                {"primary": k2_route[0], "fallbacks": k2_route[1:]}
            )
            if candidate["source"] == "katailyst2":
                resolved = candidate
    return labelled_route(resolved["provider"], resolved["model"], resolved["fallbacks"])


def labelled_route(
    provider: str, model: str, fallbacks: Iterable[Mapping[str, str]]
) -> list[dict[str, str]]:
    """A route as readiness names it: primary, then fallback-1, fallback-2, ..."""
    return [
        {"provider": provider, "model": model, "role": "primary"},
        *[
            {**dict(route), "role": f"fallback-{index}"}
            for index, route in enumerate(fallbacks, start=1)
        ],
    ]


def agent_ref(env: Mapping[str, str]) -> str | None:
    configured = _clean(env, "HLT_AGENT_REF")
    if configured:
        return configured
    agent_id = (_clean(env, "AGENT_ID") or "cleo").lower()
    return AGENT_REFS.get(agent_id)


def runtime_lane(env: Mapping[str, str]) -> str:
    agent_id = (_clean(env, "AGENT_ID") or "cleo").lower()
    return AGENT_RUNTIME_LANES.get(agent_id, "hermes")


def agent_surface(env: Mapping[str, str]) -> str:
    """`slack` (default) or `missions` (`HLT_AGENT_SURFACE=missions` for non-Slack helpers)."""
    requested = (_clean(env, "HLT_AGENT_SURFACE") or "").lower()
    return "missions" if requested == "missions" else "slack"


def build_custom_providers(env: Mapping[str, str]) -> list[dict[str, Any]]:
    """Wire HLT's central Plan Door as an OpenAI-compatible provider without writing literal secrets."""
    url = _clean(env, "HLT_PLAN_DOOR_URL")
    token = _clean(env, "HLT_PLAN_DOOR_TOKEN")
    if not url or not token:
        return []
    base_url = url.rstrip("/")
    if not base_url.endswith("/v1"):
        base_url = f"{base_url}/plan/v1" if not base_url.endswith("/plan/v1") else base_url
    return [
        {
            "name": "hlt-plans",
            "base_url": base_url,
            "api_key": "${HLT_PLAN_DOOR_TOKEN}",
        }
    ]


def build_mcp_servers(env: Mapping[str, str]) -> dict[str, Any]:
    """Mount only the servers whose URL is actually configured.

    A half-configured environment should yield a smaller working config, not a
    config with dangling entries that fail every tool call at runtime.
    """
    servers: dict[str, Any] = {}
    for name, url_env, token_env in MCP_TARGETS:
        url = _clean(env, url_env)
        if not url:
            continue
        server: dict[str, Any] = {
            "url": url,
            "enabled": True,
            # Server-initiated LLM calls are ON by default upstream and billed
            # to us. Only enable per-server for servers we control.
            "sampling": {"enabled": False},
        }
        if _clean(env, token_env):
            server["headers"] = {"Authorization": f"Bearer ${{{token_env}}}"}
        servers[name] = server
    return servers


def build_slack(env: Mapping[str, str]) -> dict[str, Any]:
    """Top-level `slack:` — only the keys Hermes bridges from here.

    Note there are three Slack config namespaces and they are NOT
    interchangeable; keys like rich_blocks belong under platforms.slack.extra
    and are silently ignored if placed here.
    """
    slack: dict[str, Any] = {
        "require_mention": True,
        # Top-level channel work still requires a mention. Once the private
        # participant resolver admits one or more explicitly named agents in a
        # thread, ordinary unmentioned human follow-ups remain conversational
        # with that participant set; every uninvited agent stays silent.
        "strict_mention": False,
        # Scheduled briefs open their own thread and stay conversational there.
        "cron_continuable_surface": "thread",
    }
    channels = _csv(env, "SLACK_ALLOWED_CHANNELS")
    if channels:
        # Whitelist. Note this covers group DMs but NOT 1:1 DMs.
        slack["allowed_channels"] = ",".join(channels)
    return slack


def build_home_channel(env: Mapping[str, str]) -> dict[str, Any] | None:
    """`platforms.slack.home_channel` — where cron output lands.

    Unset, Hermes posts a "No home channel is set" notice at the start of every
    new session and tells the user to type `/hermes sethome`. That was the FIRST
    thing a new teammate ever saw from this agent, and the command it names does
    not work unless the Slack manifest declares `/hermes` — ours did not.

    Setting it here removes the notice for everyone, with nobody having to run
    anything. Shape matches upstream `HomeChannel.to_dict()`.

    Format: `SLACK_HOME_CHANNEL="C0BN349TRU7|#cleo"` (id, optional label).
    A value with no channel id is ignored rather than written half-formed — a
    malformed home channel silently breaks cron delivery.
    """
    raw = _clean(env, "SLACK_HOME_CHANNEL")
    if not raw:
        return None
    chat_id, _, name = raw.partition("|")
    chat_id = chat_id.strip()
    if not chat_id:
        return None
    return {
        "platform": "slack",
        "chat_id": chat_id,
        "name": name.strip() or chat_id,
    }


def build_platforms(env: Mapping[str, str]) -> dict[str, Any]:
    """`platforms.slack` — the namespace that carries the good Slack features."""
    extra: dict[str, Any] = {
        # Hermes defaults every messaging platform to a pairing/allowlist policy
        # and DENIES unknown senders. For a workspace bot that means silence for
        # everyone but a named list — so DMs and channels are opened explicitly
        # here, and GATEWAY_ALLOW_ALL_USERS carries the matching env opt-in.
        #
        # Effect approvals happen at execution rather than by hiding the
        # workbench from teammates. Privileged slash commands remain
        # admin-gated independently.
        "dm_policy": "open",
        "group_policy": "open",
        # Real Block Kit: section headers, native tables, nested lists.
        "rich_blocks": True,
        # 👍/👎 on answers, so we learn what lands.
        "feedback_buttons": True,
        "assistant_thread_titles": True,
        "user_allowed_commands": list(USER_ALLOWED_COMMANDS),
        # Slack renders these as one-tap starters at the Agent/Assistant entry
        # point. A new engineer opening her for the first time should not have
        # to guess what she is for — max 4, and they are the four questions
        # this whole agent exists to answer.
        "suggested_prompts": list(SUGGESTED_PROMPTS),
        # Shown in the composer footer while she works. The default is
        # "is thinking...", which says nothing about a bot that may be doing a
        # multi-minute read across five repos.
        "typing_status_text": "is digging through the estate…",
        # Keep upstream's mention event visible long enough for the HLT
        # pre-dispatch hook to classify it. The hook then suppresses every
        # bot-authored turn: bots cannot recruit participants, transfer thread
        # ownership, or trigger a reply loop. Human-authored explicit mentions
        # and human follow-ups are the only participant inputs.
        "allow_bots": "mentions",
    }
    admins = _csv(env, "SLACK_ADMIN_USERS")
    if admins:
        # Distinct list objects: sharing one would make PyYAML emit an
        # anchor/alias pair, which is valid but unreadable in a config a human
        # may need to debug.
        extra["allow_admin_from"] = list(admins)
        extra["group_allow_admin_from"] = list(admins)

    slack: dict[str, Any] = {
        # Slack's Assistant status line is ephemeral. Keep it on so a long
        # research turn feels alive without adding one progress post per tool.
        "typing_indicator": True,
        # Default posts "♻️ Gateway online" into the workspace on every
        # redeploy. Operator noise for end users.
        "gateway_restart_notification": False,
        "extra": extra,
    }
    home = build_home_channel(env)
    if home:
        slack["home_channel"] = home
    surface = agent_surface(env)
    platforms: dict[str, Any] = {} if surface == "missions" else {"slack": slack}
    if _clean(env, "OPENCLAW_HQ_HOOK_TOKEN"):
        # K2's existing external-run adapter speaks the OpenClaw hook envelope.
        # Keep the public compatibility route on this wrapper and dispatch it
        # over loopback into Hermes' native run lifecycle. The API server is
        # never exposed on Render's public interface.
        platforms["api_server"] = {
            "enabled": True,
            "extra": {
                "host": "127.0.0.1",
                "port": 8642,
            },
        }
    return platforms


def slack_toolsets(servers: Mapping[str, Any]) -> list[str]:
    """The Slack allowlist, including one entry per configured MCP server.

    `platform_toolsets` is an ALLOWLIST, and every MCP server registers its
    tools under a dynamic toolset named `mcp-<server>` (`tools/mcp_tool.py`:
    `toolset_name = f"mcp-{self.name}"`). Listing the servers under
    `mcp_servers` connects them; it does NOT grant their tools to a platform
    whose toolset list omits them.

    Cleo shipped that way. `/health` reported
    `mcp_mounted: [codegraph, gpt-researcher, katailyst2, linear]` and
    `mcp_without_token: []` — both true — while she had not one of their tools
    and told a teammate: "they're not actually available to me in this
    session." Connected is not granted.

    Derived from the servers actually configured, so adding an MCP server
    grants it automatically and an unconfigured one never appears.
    """
    return list(SLACK_TOOLSETS) + sorted(f"mcp-{name}" for name in servers)


# A K2 mission runs unattended, so nobody can answer an approval card or a
# clarifying question. These toolsets either always need one there (shell,
# code, schedules, sub-agents, paid media) or a live screen that the API host
# lacks (browser, computer). Offering them only cost each call their schemas
# and a wasted turn: on 19 Oct a "use no tools" proof still tried
# execute_code and terminal before answering.
UNATTENDED_EXCLUDED_TOOLSETS = frozenset(
    {
        "terminal",
        "code_execution",
        "browser",
        "computer_use",
        "cronjob",
        "clarify",
        "delegation",
        "image_gen",
        "tts",
    }
)


def api_server_toolsets(servers: Mapping[str, Any]) -> list[str]:
    """Slack's workbench minus what cannot run unattended.

    Native reads, skills and every MCP server stay; spillover ownership is
    session-bound.
    """
    return [
        name
        for name in slack_toolsets(servers)
        if name not in UNATTENDED_EXCLUDED_TOOLSETS
    ]


def build_config(
    env: Mapping[str, str],
    grounding_dir: str = DEFAULT_GROUNDING_DIR,
    model_selection: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    selection = model_selection or default_model_route_selection()
    servers = build_mcp_servers(env)
    registry_ref = agent_ref(env)
    host_runtime_lane = runtime_lane(env)
    runtime_hint = (
        "You run as a capable hosted Slack teammate on Render with terminal, "
        "file, browser, computer, schedule, MCP, and K2 tools. Reads, research, "
        "drafts, staging, and reversible internal configuration proceed "
        "automatically; ask at the moment of any external send, publish, delete, "
        "spend, credential rotation, or access grant. "
        f"Your runtime lane is {host_runtime_lane}. Long work is fine; open one "
        "native evolving Slack stream immediately, acknowledge in its first "
        "chunk, add useful human-readable progress there as often as warranted, "
        "and seal that same stream once with the finished answer. Never expose "
        "raw tool, command, path, provider, or retry narration."
    )
    if registry_ref:
        runtime_hint += (
            f" Your registry identity is {registry_ref}. The host injects one "
            "Katailyst2 wishing-well draw for each substantive turn through its "
            "durable start/get door; judge the live candidates freely and do not "
            "start a duplicate draw. "
            "Your canonical runtime pack is already installed; do not fetch it "
            "again inside a turn. For registry.get, start with card or concise; "
            "when the task needs a block's own text, call registry.get with "
            "only its ref (no format) and read body_md. artifactId loads one "
            "attachment listed in that block's artifacts array; never invent one."
        )

    model_provider = str(selection["provider"])
    model_name = str(selection["model"])

    config: dict[str, Any] = {
        "_generated_by": GENERATED_BY,
        "model": {
            "provider": model_provider,
            "default": model_name,
            # This is an output ceiling for one provider call, not a context
            # limit. Upstream otherwise advertised the model's 128k maximum to
            # OpenRouter, which pre-authorized a worst-case response and failed
            # a small Slack diagram with HTTP 402 before generation began.
            "max_tokens": DEFAULT_MAX_TOKENS,
        },
        "agent": {
            "max_turns": DEFAULT_MAX_TURNS,
            # Interactive Slack work gets a faster final-summary fail-safe;
            # API/K2 runs keep the full global budget above.
            "platform_max_turns": {"slack": DEFAULT_SLACK_MAX_TURNS},
            # Fixes the "stops after stating intent" failure on some models.
            "intent_ack_continuation": True,
            # Default 180s posts "still working" into a shared channel every
            # three minutes.
            "gateway_notify_interval": 900,
            # The upstream inactivity warning is a separate permanent message
            # containing tool/config diagnostics. Native Slack progress already
            # lives in the one evolving stream, so disable that second bubble.
            "gateway_timeout_warning": 0,
            # Bounded same-route retry; there is no lower-model fallback.
            "api_max_retries": 1,
            # High leaves room for visible, useful work within Slack's turn cap.
            "reasoning_effort": "high",
            "environment_hint": runtime_hint,
        },
        # Both the identity file and the composed runtime doctrine are allowed
        # a useful slice of a modern long-context model. Upstream otherwise
        # falls back to 20k when model metadata is not resolved at prompt build.
        "context_file_max_chars": 50_000,
        # Bound externally-triggered runs separately from Slack work. This is
        # the exact path the pinned API adapter reads; placing the cap in the
        # platform's `extra` mapping looks plausible but is ignored upstream.
        # Cleo's Render container also owns the Slack gateway, MCP clients,
        # dashboard, and one external API worker. A second externally-triggered
        # run can briefly double the model/tool process set and exhaust the
        # starter container before the supervisor can report why. Queue the
        # second request instead; interactive Slack remains independent.
        "gateway": {"api_server": {"max_concurrent_runs": 1}},
        # Prefer each platform's native stream when it has one, with progressive
        # edit fallback elsewhere. Slack's stream is the final message itself.
        "streaming": {
            "enabled": True,
            "transport": "auto",
            "edit_interval": 1.0,
            "buffer_threshold": 40,
            "cursor": " ▉",
        },
        "display": {
            # Codex phase=commentary is the intended polished progress lane.
            # It is folded into the one Slack-native stream by the pinned patch;
            # private reasoning remains hidden below.
            "show_commentary": True,
            "platforms": {
                "slack": {
                    # One chat.startStream reply begins with an immediate host
                    # acknowledgement, carries meaningful commentary, and is
                    # sealed exactly once with the final response.
                    "streaming": True,
                    # Progress comes from concise phase=commentary chunks in
                    # the same native stream. Tool lifecycle verbs are kept
                    # off so internal tool names never become presentation.
                    "live_status": "off",
                    "tool_progress": "off",
                    "interim_assistant_messages": True,
                    "long_running_notifications": False,
                    "busy_ack_detail": False,
                    "show_reasoning": False,
                }
            }
        },
        # Project-context discovery reads AGENTS.md from here.
        "terminal": {"cwd": grounding_dir},
        # A scheduled run has nobody at the keyboard to approve anything, so it
        # must not be able to ask. Upstream already defaults to deny; pinning it
        # means a future default flip cannot quietly hand an unattended job the
        # ability to approve its own dangerous call.
        "approvals": {"mode": "manual", "cron_mode": "deny"},
        # Upstream default is `edge`, and having ELEVENLABS_API_KEY set is
        # deliberately NOT enough — "Inference credentials do not imply consent
        # to paid speech generation" (tools/tts_tool.py). So the tool gate
        # `check_tts_requirements` returned False and text_to_speech was
        # unavailable every turn while /health cheerfully reported the key
        # present. Naming the provider is the opt-in.
        "tts": {"provider": "elevenlabs"},
        # Per-tool provider selection, which is the documented surface — see
        # upstream's Nous Tool Gateway: `tools.web_search.provider` /
        # `tools.image_generation.provider`, with `use_gateway` routing a call
        # through a Portal subscription instead of our own key.
        #
        # `check_web_api_key` needs a backend that actually resolves; with none
        # configured the ENTIRE `web` toolset is unavailable and she cannot
        # search at all. Firecrawl is a first-class backend and we hold a key,
        # so it is the default here — `ddgs` remains the keyless fallback for a
        # deploy with no Firecrawl credit.
        "tools": {
            "tool_search": {
                "enabled": "auto",
                "search_default_limit": DEFAULT_TOOL_SEARCH_LIMIT,
                "max_search_limit": MAX_TOOL_SEARCH_LIMIT,
                "listing": "auto",
                "listing_max_tokens": TOOL_LISTING_MAX_TOKENS,
                "always_loaded": list(ALWAYS_LOADED_TOOLS),
            },
            "web_search": {
                "provider": _clean(env, "WEB_SEARCH_BACKEND")
                or ("firecrawl" if _clean(env, "FIRECRAWL_API_KEY") else "ddgs")
            },
            "image_generation": {"provider": "fal"},
        },
        "web": {
            "backend": _clean(env, "WEB_SEARCH_BACKEND")
            or ("firecrawl" if _clean(env, "FIRECRAWL_API_KEY") else "ddgs")
        },
        # The top-level `toolsets` key is deprecated and ignored upstream; this
        # per-platform map is the one that is actually read.
        "platform_toolsets": {
            "slack": slack_toolsets(servers),
            **(
                {"api_server": api_server_toolsets(servers)}
                if _clean(env, "OPENCLAW_HQ_HOOK_TOKEN")
                else {}
            ),
        },
        # Per-surface prompt guidance. Top-level key, NOT under `platforms` —
        # a third Slack namespace, and putting it in the wrong one is silently
        # ignored like every other misplaced Slack key in this file.
        "platform_hints": {"slack": {"append": SLACK_PLATFORM_HINT}},
        # Native Hermes cap applies to both batch and background specialists.
        # Keep the main Slack teammate available while two children work.
        "delegation": {"max_concurrent_children": 2},
        "slack": build_slack(env),
        "platforms": build_platforms(env),
        "memory": {
            "memory_enabled": True,
            # USER.md is singular — "what the agent knows about the user". With
            # a whole workspace talking to one agent makes that profile thrash.
            "user_profile_enabled": False,
            # Otherwise one person's thread writes durable facts for everyone.
            "write_approval": True,
        },
        # Prevent unreviewed auto-skill creation from silently drifting shared
        # workflows (KAT-1305); reusable skills belong in Katailyst's Library.
        "skills": {"write_approval": True},
        "privacy": {"redact_pii": True},
        "security": {"allow_lazy_installs": False},
        # Managed fleet learning belongs in K2. Upstream's automatic background
        # reviewer replayed the just-finished 57K-78K-token Slack session through
        # five additional model calls, then could not write the user-owned skill
        # it proposed. Disabling that hidden replay does not remove any user tool
        # or interactive capability.
        "auxiliary": {"background_review": {"enabled": False}},
        # Large MCP payloads remain fully recoverable on the durable agent disk;
        # only the active-context preview is bounded here.
        "tool_budget": {
            "mcp_result_size_chars": DEFAULT_MCP_RESULT_SIZE_CHARS,
        },
        # Alec's single-user state.db is already 103 MB; this box is shared.
        "sessions": {"auto_prune": True},
        "session_reset": {"mode": "both", "idle_minutes": 1440},
        # Nothing pinned but the system prompt, rolling summary and recent tail
        # — right for long-lived Slack threads.
        "compression": {
            "enabled": True,
            "threshold_tokens": DEFAULT_COMPRESSION_THRESHOLD_TOKENS,
            "protect_first_n": 0,
            # Routine compaction is internal work, not a teammate-facing
            # message. Hermes v0.21 suppresses it by default; pin the contract
            # so a future default cannot reintroduce "compaction complete".
            "progress_notices": False,
        },
        "prompt_caching": {"cache_ttl": "1h"},
        # Back to upstream's default (off). This existed so the three product
        # briefs would land in the home channel's session and stay continuable;
        # those briefs are retired, and it earns nothing for what is left.
        #
        # It is NOT the #agent-logs noise, and turning it off does not quieten
        # that channel — read `cron/scheduler.py` before assuming otherwise.
        # The "Cronjob Response: … To stop or manage this job" wrapper comes
        # from `cron.wrap_response` on the PRIMARY delivery; the mirror is
        # explicitly given the clean, unwrapped text. Mirroring is also scoped
        # to a job's own origin session, and the fleet checks are origin-less
        # script jobs that deliver to #agent-logs by name, so they were never
        # mirrored. The jobs themselves are retired in `cron_seed.py`.
        "cron": {"mirror_delivery": False},
        # The curator archives unused skills after 90 days. Ours are shipped in
        # the image and are meant to persist.
        "curator": {"prune_builtins": False},
        # A user plugin is the pinned runtime's supported turn-context seam.
        # It draws one bounded K2 packet and injects it ephemerally per mission;
        # no Hermes fork and no Slack transport interception are involved.
        "plugins": {"enabled": ["hlt-k2-context"]},
    }

    # An explicit empty list clears any cached recovery chain from an older
    # generated config; omission can preserve it in native consumers.
    config["fallback_providers"] = [dict(route) for route in selection["fallbacks"]]

    custom_providers = build_custom_providers(env)
    if custom_providers:
        config["custom_providers"] = custom_providers

    if servers:
        config["mcp_servers"] = servers
    return config


def _existing_is_operator_owned(path: Path) -> bool:
    try:
        existing = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    except (OSError, yaml.YAMLError):
        # Unreadable or corrupt: treat as ours and rewrite a known-good file.
        return False
    return isinstance(existing, dict) and existing.get("_generated_by") != GENERATED_BY


def render(
    env: Mapping[str, str] | None = None,
    home: str | os.PathLike[str] | None = None,
    model_selection: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Write config.yaml and return a secret-free summary for ``/health``."""
    env = os.environ if env is None else env
    home_path = Path(home or _clean(env, "HERMES_HOME") or "/data/hermes")
    home_path.mkdir(parents=True, exist_ok=True)
    path = home_path / "config.yaml"
    selection = model_selection or default_model_route_selection()

    config = build_config(
        env, grounding_dir=str(home_path / "grounding"), model_selection=selection
    )
    servers: dict[str, Any] = config.get("mcp_servers", {})
    slack_display = config["display"]["platforms"]["slack"]
    summary: dict[str, Any] = {
        "config_path": str(path),
        "model": config["model"]["default"],
        "model_provider": config["model"]["provider"],
        "configured_model_route": labelled_route(
            config["model"]["provider"],
            config["model"]["default"],
            config.get("fallback_providers", []),
        ),
        # Where the route came from: katailyst2 (the agent's record),
        # reviewed_default (K2 names none), or reviewed_default_k2_refused.
        "model_route_selection": {
            "source": selection["source"],
            "k2Route": list(selection.get("k2Route") or []),
            "reason": selection.get("reason") or "",
        },
        "max_tokens": config["model"]["max_tokens"],
        "reasoning_effort": config["agent"]["reasoning_effort"],
        "max_turns": config["agent"]["max_turns"],
        "slack_max_turns": config["agent"]["platform_max_turns"]["slack"],
        "slack_tool_round_limit": DEFAULT_SLACK_TOOL_ROUNDS,
        "compression_threshold_tokens": config["compression"]["threshold_tokens"],
        "mcp_result_size_chars": config["tool_budget"]["mcp_result_size_chars"],
        "tool_search": {
            "default_limit": config["tools"]["tool_search"]["search_default_limit"],
            "max_limit": config["tools"]["tool_search"]["max_search_limit"],
            "listing_max_tokens": config["tools"]["tool_search"]["listing_max_tokens"],
            "always_loaded": config["tools"]["tool_search"]["always_loaded"],
        },
        "background_review_enabled": config["auxiliary"]["background_review"][
            "enabled"
        ],
        "agent_ref": agent_ref(env) or "",
        "agent_surface": agent_surface(env),
        "plan_door_configured": bool(build_custom_providers(env)),
        "runtime_lane": runtime_lane(env),
        "deploy_commit": _clean(env, "RENDER_GIT_COMMIT") or "",
        "hermes_upstream_ref": _clean(env, "HERMES_UPSTREAM_REF") or "",
        "host_runtime_contract_version": HOST_RUNTIME_CONTRACT_VERSION,
        "openrouter_key_present": bool(_clean(env, "OPENROUTER_API_KEY")),
        "web_search_backend": config.get("tools", {})
        .get("web_search", {})
        .get("provider", ""),
        # What Hermes was ACTUALLY handed, mcp-* grants included — not the
        # static tuple. Reporting the tuple hid the fact that four mounted MCP
        # servers had none of their tools granted.
        "slack_toolsets": config.get("platform_toolsets", {}).get(
            "slack", list(SLACK_TOOLSETS)
        ),
        "slack_admins_configured": bool(_csv(env, "SLACK_ADMIN_USERS")),
        "slack_channel_allowlist": bool(_csv(env, "SLACK_ALLOWED_CHANNELS")),
        "slack_senders_allowed": (
            "all"
            if (_clean(env, "GATEWAY_ALLOW_ALL_USERS") or "").lower() == "true"
            else ("allowlist" if _csv(env, "SLACK_ALLOWED_USERS") else "none")
        ),
        # The image and audio toolsets are loaded either way; without their key
        # the tool exists and fails at call time, so the agent offers a diagram
        # and then cannot produce one. Report the credential, not the toolset.
        "media_backends": {
            "image_generate": bool(_clean(env, "FAL_KEY")),
            "text_to_speech": bool(_clean(env, "ELEVENLABS_API_KEY")),
        },
        # The cron briefs deliver here; reported so /health shows an unset
        # home channel rather than leaving the briefs quietly unseeded.
        "home_channel_id": (build_home_channel(env) or {}).get("chat_id", ""),
        "slack_presentation": {
            "one_message_stream": (
                slack_display["streaming"] is True
                and slack_display["interim_assistant_messages"] is True
            ),
            "transport": "native_stream",
            "tool_progress": slack_display["tool_progress"],
            "live_status": slack_display["live_status"],
            # The ephemeral working-status line ("is digging through the
            # estate…") keeps a long turn alive without a permanent post.
            "assistant_status": bool(
                config.get("platforms", {}).get("slack", {}).get("typing_indicator")
            ),
            # Codex phase=commentary narration gate — read by agent_init from
            # the TOP-LEVEL display section only.
            "show_commentary": config.get("display", {}).get("show_commentary"),
        },
        "slack_conversation": {
            "top_level_requires_mention": config["slack"]["require_mention"],
            "thread_continuation_enabled": not config["slack"]["strict_mention"],
        },
        "k2_context_plugin": {
            "enabled": "hlt-k2-context" in config.get("plugins", {}).get("enabled", []),
            "version": K2_CONTEXT_PLUGIN_VERSION,
        },
        "external_dispatch": {
            "configured": bool(_clean(env, "OPENCLAW_HQ_HOOK_TOKEN")),
            "public_path": "/hooks/agent",
            "status_path": "/hooks/agent/runs/{runId}",
            "activation_path": "/activationz",
            "readiness_path": "/readyz",
            "hermes_loopback": "http://127.0.0.1:8642/v1/runs",
        },
        "mcp_mounted": sorted(servers),
        "mcp_unconfigured": [n for n, _, _ in MCP_TARGETS if n not in servers],
        "mcp_without_token": sorted(
            n for n, s in servers.items() if "headers" not in s
        ),
        "written": False,
        "preserved_operator_config": False,
    }

    if path.exists() and _existing_is_operator_owned(path):
        summary["preserved_operator_config"] = True
        # The values above describe the config we intended to write. Once an
        # operator-owned file wins, they are no longer proof of what Hermes
        # will load, so readiness must fail closed rather than assume them.
        summary["k2_context_plugin"]["enabled"] = False
        summary["external_dispatch"]["configured"] = False
        return summary

    path.write_text(yaml.safe_dump(config, sort_keys=False), encoding="utf-8")
    summary["written"] = True
    return summary


if __name__ == "__main__":
    for key, value in render().items():
        print(f"[agent] config {key}: {value}")
