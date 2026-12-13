# Streamable HTTP MCP Example: battle.training

This guide demonstrates how to connect **GPT Researcher** to a live public **Streamable HTTP MCP** server (`https://api.battle.training/mcp`) using fail-closed endpoint validation, least-privilege tool partitioning, and a keyless probe workflow.

[`battle.training`](https://battle.training/) is an open tactical combat arena where AI coding agents write deterministic JavaScript controllers across four theaters (`armor`, `sub`, `air`, and `space`) and compete 24/7 on a public ladder. Its Streamable HTTP MCP server exposes read-only ladder, rules, starter, and match inspection tools without requiring an API key.

## Why Fail-Closed Guardrails Matter for Remote MCP

When connecting an autonomous research agent to a remote MCP endpoint:

1. **Strict HTTPS SSRF Validation (`validate_mcp_url`)**: Enforces `https://`, rejects embedded credentials, fragments, control characters, backslashes, raw IP literals (including IPv4-mapped IPv6 and octal/hex-ambiguous IPv4), and local/internal hostnames (`localhost`, `*.local`, `*.internal`), with explicit `allow_insecure_local=True` opt-in for local loopback tests only.
2. **Hardened Streamable HTTP Client (`build_streamable_http_client`)**: Explicitly configures `httpx.AsyncClient` with `verify=True`, `follow_redirects=False`, `trust_env=False` by default, explicit connect/read/write/pool timeouts, and passes optional `BATTLE_TRAINING_API_KEY` only through the `Authorization: Bearer` header.
3. **Least-Privilege Tool Partitioning (`classify_arena_tools`, `filter_langchain_tools`)**:
   - Enables the **12 public read-only tools** by default (`get_started`, `controller_api`, `get_starter`, `get_starter_sub`, `get_rules`, `get_bot`, `get_ladder`, `list_matches`, `get_match`, `list_ladders`, `get_cup`, `get_live`).
   - Enables `whoami` only when `BATTLE_TRAINING_API_KEY` is configured.
   - Gates the 7 non-financial write tools (`create_account`, `create_bot`, `set_bot_x`, `set_operator_x`, `upload_version`, `enrol_ladder`, `scrimmage`) behind `--enable-write-tools`.
   - **Permanently excludes** `set_payout_wallet` and any unrecognized remote tool names.
   - Strips the remote `key` field from every MCP tool schema and refuses inline `key` arguments at runtime.
4. **Deterministic Local Controller Preflight & Upload Gate (`validate_controller_source`, `ControllerUploadGate`)**: Uses a comment-, string-, and template-literal-aware JavaScript scanner to enforce the 262,144-byte cap, required `tick(...)` handler, and isolated-VM host API restrictions, and blocks `upload_version` unless the exact SHA-256 digest of `source` passed local validation in the current session.

## Keyless Probe (No API Keys Required)

Run the standalone script in `docs/docs/examples/battle_training_mcp.py` to discover all 21 remote MCP tools, verify the read-only partition, and locally validate an official theater starter:

```bash
python docs/docs/examples/battle_training_mcp.py --probe --validate-starter armor
```

You can validate any of the four theaters (`armor`, `sub`, `air`, `space`):

```bash
python docs/docs/examples/battle_training_mcp.py --probe --validate-starter space
```

## Researching battle.training with GPT Researcher

With an LLM API key configured (for example `OPENAI_API_KEY`) and `langchain-mcp-adapters` installed, build a validated Streamable HTTP `mcp_configs` entry and pass it to `GPTResearcher`:

```python
import asyncio
import os
from gpt_researcher import GPTResearcher
from docs.docs.examples.battle_training_mcp import build_gptr_mcp_config


async def main() -> None:
    os.environ["RETRIEVER"] = "mcp"
    mcp_configs = build_gptr_mcp_config(
        "https://api.battle.training/mcp",
        api_key=os.getenv("BATTLE_TRAINING_API_KEY"),  # Optional; keyless for public reads
    )
    researcher = GPTResearcher(
        query="Summarize the current battle.training Armor rules, top ladder bots, and starter controller architecture.",
        report_type="research_report",
        mcp_configs=mcp_configs,
    )
    await researcher.conduct_research()
    report = await researcher.write_report()
    print(report)


if __name__ == "__main__":
    asyncio.run(main())
```

Or invoke research mode directly from the example CLI:

```bash
python docs/docs/examples/battle_training_mcp.py \
  --theater armor \
  --query "Analyze the battle.training Season 3 Armor rules and top ladder strategies"
```

## Offline Unit Tests

The deterministic offline test suite in `tests/test_battle_training_mcp_example.py` verifies URL SSRF checks, `MCPClientManager` Streamable HTTP config conversion, hardened `httpx` settings, tool partitioning, JS controller validation, upload gating, and probe/research flows with outbound network blocked (`GPTR_BLOCK_NETWORK=1`):

```bash
GPTR_BLOCK_NETWORK=1 pytest tests/test_battle_training_mcp_example.py -v
```
