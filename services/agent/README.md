# HLT agent runtime adapter

Mastery Research is the reusable research core. Katailyst2 is the canonical
registry/orchestration layer for product and facilitator agents. This directory
packages those agents for the current Hermes/Slack deployment; it is not the
authority that turns Mastery Research into a Nursing-Mastery-only tool.

One image, any HLT agent (`KAT-782`). Set `HLT_AGENT_REF` (for example `agent:cleo`, `agent:lila`, `agent:victoria`, `agent:julius`, or a helper ref) so the container boots that agent's Katailyst2 runtime pack and reports it in `/health`. Set `HLT_AGENT_SURFACE=missions` for non-Slack helper containers or pre-cutover Hostinger boxes so `/health` and `/readyz` validate K2 brain + `/hooks/agent` readiness without requiring a Slack app. When `HLT_PLAN_DOOR_URL` and `HLT_PLAN_DOOR_TOKEN` are set, `render_config.py` mounts `hlt-plans` pointing at the shared Plan Door before prepaid fallbacks. Agents without a bundled outage copy in `grounding/<agent>/` wait for Katailyst2 rather than booting as Cleo. Legacy `AGENT_ID` (`cleo` or `brian`) continues to work when `HLT_AGENT_REF` is unset. For Hostinger KVM 2 boxes (one lead agent plus missions-only helpers behind a minimal HTTPS Caddy door), see [`ops/hostinger-box-kit/README.md`](../../ops/hostinger-box-kit/README.md).

The Slack face of the estate. Runs the NousResearch Hermes runtime with
MCP mounts to GPT Researcher, codegraph, Katailyst2 and Linear, with memory on a
Render disk.

**"Hermes" is the runtime, not the agent.** `agent:hermes`
in Katailyst2 is the fleet orchestrator persona — a different thing — so never
call these agents Hermes in docs, Slack, or the registry. The Render service keeps the
hostname `hlt-hermes` only because Render cannot rename a service in place.

Do not preserve a dated “live” claim here. `/health` is the current authority:
it separates configured routes from observed provider success, verifies Slack's
actual OAuth grant, proves the canonical Katailyst2 door and Cleo contract, and
reports the reversible retirement state of the old recurring briefs.

The open work on Cleo (quick wins, her Katailyst page, the Hermes v0.22.2
upgrade on a test copy, Slack, weekly work, Linear, model route) is tracked in
[`docs/prd/cleo-plan.md`](../../docs/prd/cleo-plan.md).

## How the container is put together

`health_gateway.py` is the main process. It:

1. installs the reviewed bundled `SOUL.md`/`AGENTS.md` outage fallback and the
   `hlt-k2-context` Hermes plugin ([`grounding.py`](./grounding.py)),
2. renders `$HERMES_HOME/config.yaml` from the environment
   ([`render_config.py`](./render_config.py)),
3. asks canonical Katailyst2 for the bearer-bound `agent:cleo` runtime pack,
   installs that pack into Hermes' real prompt files only when it is active,
   and proves the independent async mission-time Well door,
4. resolves the exact human-invited HLT agent participant set before Hermes can
   type or call a model,
5. supervises `hermes gateway` as a child when `AGENT_ENABLE_GATEWAY=1`,
6. serves operator health plus authenticated K2 activation/dispatch routes on
   `$PORT`.

The supervisor exists for a specific reason: Hermes reaches Slack over **Socket
Mode**, an outbound WebSocket. It never binds a port. Render runs this as a *web
service* with a health check, so if `hermes gateway` were the main process
nothing would answer on `$PORT` and every deploy would roll back.

## Capability and effect boundary

Slack agents receive the practical workbench required to finish real missions:
web and vision, files and code, browser/computer work, schedules, delegation,
media, and progressively discovered MCP/K2 tools. Access to a capable tool is
not itself a reason to stop. Reads, research, reasoning, drafts, staging, and
reversible internal configuration proceed automatically.

The `hlt-k2-context` pre-tool hook applies one shared effect contract. It asks
at external send/publish, paid generation, deletion, credential/access changes,
and protected production changes. AgentMail identity is resolved per agent;
reads and draft work remain automatic while send/reply/forward/schedule cross
the approval boundary. Browser/computer observation stays automatic and
effectful input is classified at execution time.

Two env vars matter as much as the toolset:

- `SLACK_ADMIN_USERS` — **set this before going live.** With no admin list,
  Hermes disables slash-command gating entirely and every workspace member can
  run `/model`, `/yolo` and `/cron`. `/health` reports
  `config.slack_admins_configured: false` when it is missing, and boot logs a
  warning.
- `SLACK_ALLOWED_CHANNELS` — channel whitelist. Covers group DMs but **not**
  1:1 DMs.

## Where an agent's knowledge lives

| Slot | Content | Why there |
|---|---|---|
| Katailyst2 `agents.runtime_pack` for `agent:cleo` | active identity, doctrine, proclivities, bindings and policies | canonical brain, resolved for `paperclip_hermes` with the agent-bound token |
| [`grounding/cleo/SOUL.md`](./grounding/cleo/SOUL.md) + bundled AGENTS files | reviewed snapshot | used only during a declared K2 service/transport outage, never for a missing agent or bad token |
| `hlt-k2-context` Hermes plugin | resolve the exact human-invited Slack participant set, then start one durable `katailyst.well.start` draw for each substantive turn and hand its exact `get` handle to the model without waiting | participation decisions are private local receipts; compact registry search is the fallback for an incomplete Well tool surface; injected mission context is ephemeral and never persisted into transcript or memory |
| `$HERMES_HOME/memories/MEMORY.md` | genuinely learned deltas | agent-written, approval-gated, ~2200 chars |

Cleo's durable registry identity is the unversioned `agent:cleo`; K2 owns the
current revision. This hosted body reports `runtime_lane: hermes`. At boot it
discovers either MCP dialect (`agents.runtime_pack`/`agents_runtime_pack`,
`katailyst.well.start`/`katailyst_well_start`, and their `get`/compatibility
forms) from `tools/list`; the model-facing Hermes
names are separately prefixed `mcp__katailyst2__...`. Mounting the MCP is not
identity proof, so the runtime-pack call deliberately omits `agentRef`: only an
agent-bound token can return Cleo.

Company facts do **not** go in `MEMORY.md`: it is capped, frozen per session,
agent-mutable, and the background reviewer edits it.

> Historical trap: an earlier version seeded `$HERMES_HOME/memory/*.md`. Hermes
> reads `$HERMES_HOME/memories/MEMORY.md` — plural directory, fixed filenames —
> so nothing ever read those files.

Config is generated, never hand-written. `render_config.py` writes it at boot,
mounting only the MCP servers whose URL is set and writing tokens as `${VAR}`
references so the disk never holds a secret. Generated files carry
`_generated_by: hlt-render-boot`; drop that line to hand-edit and boot will
leave your file alone and say so in `/health`.

## Env

| Var | Purpose |
|-----|---------|
| `OPENROUTER_API_KEY` | Inference credential for OpenRouter routes (the reviewed default `openai/gpt-6-astra`, and `openai/gpt-6.1-sol` when K2 names it). A management/provisioning key is not usable. |
| Existing ChatGPT / xAI OAuth store | Preserved native credentials; they serve only when Cleo's K2 model route names `openai/…` or `xai/…`. |
| `AGENT_ENABLE_GATEWAY` | `1` starts the Slack gateway; anything else = health only |
| `AGENT_ID` | `cleo` (default) or `brian` |
| `SLACK_BOT_TOKEN` / `SLACK_APP_TOKEN` | `xoxb-…` / `xapp-…` |
| `SLACK_ADMIN_USERS` | CSV Slack user IDs allowed privileged slash commands |
| `SLACK_ALLOWED_CHANNELS` | CSV channel allowlist |
| `FIRECRAWL_API_KEY` | Selects Firecrawl for Hermes web search; the image bakes the matching SDK extra |
| `WEB_SEARCH_BACKEND` | Explicit Hermes web backend override; keyless default is DDGS |
| `GPTR_MCP_URL` / `GPTR_MCP_TOKEN` | Hosted researcher MCP |
| `CODEGRAPH_MCP_URL` / `CODEGRAPH_MCP_TOKEN` | Estate code graph |
| `KATAILYST2_MCP_URL` / `KATAILYST2_MCP_TOKEN` | Registry |
| `LINEAR_MCP_URL` / `LINEAR_MCP_TOKEN` | Roadmap (optional) |
| `HLT_AGENT_REF` | Canonical unversioned identity; `agent:cleo` |
| `HLT_AGENT_PUBLIC_ORIGIN` | Exact HTTPS origin used by K2's one-click computer handoff |
| `OPENCLAW_HQ_HOOK_TOKEN` | Shared strong bearer for K2's hosted-agent hook and Hermes' loopback run API |
| `HLT_PLAN_DOOR_TOKEN` | Bearer for the plan door (below). Unset, the door answers 503 and Katailyst uses its Gateway |
| `PLAN_DOOR_CONCURRENT_CALLS` | Max in-flight Plan Door calls (default `24`, clamped `4..64`); reflected in `callCapacity` and `/models` parallelism |
| `PLAN_DOOR_FIRST_TOKEN_TIMEOUT_S` | Seconds a ChatGPT OAuth seat may stall before headers / first SSE event before transiently degrading and failing over to the next healthy seat (default `5.0`, clamped `0.05..60.0`) |
| `K2_ACTIVATION_POLL_SECONDS` | Optional offline-to-active polling interval, bounded to 5–300 seconds (default 10) |
| `AGENT_SOCKET_FAILURE_TOLERANCE` | Consecutive Socket Mode connect failures before the observed state reads disconnected (default 5) |
| `AGENT_SOCKET_DEAD_RESTART_SECONDS` | Watchdog: bounce the gateway child after this long of observed socket outage so a live process with a dead transport cannot stay deaf for days (default 900; `0` disables) |
| `AGENT_SOCKET_WATCHDOG_MAX_CONSECUTIVE` | Watchdog give-up cap: consecutive bounces without a successful reconnect before it stops and marks `slack_socket_watchdog.exhausted` in `/health` (default 4) |
| `HERMES_HOME` | Persistent disk path (default `/data/hermes`) |

Render supplies `RENDER_GIT_COMMIT`; `/health.config.deploy_commit` exposes it
so a live agent can be tied to the exact merged build.

### Model route: Cleo's K2 record chooses, this repo reviews

Cleo's model order is a setting on her Katailyst2 record
(`policies.routing.modelRoute`, e.g. `openai/gpt-5.6-sol`, then
`xai/grok-4.6`, then `openrouter/openai/gpt-6.1-sol`; or the plan-first order
`openai/gpt-5.6-sol`, then `vercel/openai/gpt-6.1-sol`, then
`openrouter/openai/gpt-6.1-sol`). The boot reads it once
from the runtime pack before writing `config.yaml`, maps each route onto the
Hermes provider that holds that credential (`openai/` → the managed Codex pool,
`xai/` → xAI OAuth, `vercel/` → the Vercel AI Gateway key, `openrouter/` → the
API key), and checks every entry against
`APPROVED_K2_MODEL_ROUTES` in `render_config.py`. A change in K2 takes one
restart (`/health.config.model_route_restart_needed` turns true when K2 names
a different route than the one running). When K2 names no route, is unreachable, or names a route outside that
list, the boot logs it loudly and runs the reviewed default
(`openrouter/openai/gpt-6-astra`, no fallback). Clearing the route in K2 is the
rollback; adding a new route is a reviewed change to the allowlist.

`/health.config.model_route_selection.source` says where the route came from
(`katailyst2`, `reviewed_default`, `reviewed_default_k2_unavailable` or
`reviewed_default_k2_refused`, with the reason), and
`/health.config.configured_model_route` lists the exact order at high
reasoning. Slack and external API turns use this same order; persisted
session/channel `/model` overrides cannot replace it; a primary whose
subscription is signed out starts the turn on the first fallback that resolves.
If every route's
credential is missing, rejected, or not yet verified, the request stays
recoverable and readiness is false.

Each finished Slack or API turn is reported to K2 with `agents.run.record`
(`Reply on slack` / `Reply on api`, completed or failed, the model, how long,
and the error line with key-shaped strings redacted), from a background thread
in the `hlt-k2-context` plugin. Cron, subagent and interrupted turns are not
replies and are skipped. `agents.health` reads these rows to say whether
Cleo's replies work.

`model_route_readiness` checks the inference credential without exposing it.
API-key readiness does not require an unrelated Codex profile pool. The
readiness gate separately reports whether a pool or fallback is required;
`fallbackReady: false` with `fallbackRequired: false` means there is no backup,
not an outage. `gateway.observed_model_route` remains empty until a successful
model call and then identifies the provider/model that actually answered.
Configuration and key readiness alone are not proof of a successful model turn.
Cleo keeps a 32,768-token output ceiling and 24 model iterations
available for long-running API/K2 work. Interactive Slack turns have a stricter
seven-iteration ceiling plus five
tool-calling rounds; after that, the plugin blocks further tools and
tells the model to synthesize from completed evidence with missing values
labeled unknown. This preserves parallel reads and the full catalog while
preventing a routine funnel question from becoming an open-ended research run.
The working prompt still compacts at 80,000 tokens.
`/health.config.max_turns`, `/health.config.slack_max_turns`,
`/health.config.slack_tool_round_limit`, and
`/health.config.compression_threshold_tokens` expose the active limits.

K2 can lower the native API loop's turn allowance for an explicitly bounded mission:
`executionPlan.maxTurnsPerCycle → /hooks/agent.maxTurns → /v1/runs.max_iterations`.
The current K2 range is 1–12; omission leaves the normal runtime default unchanged.
The requested ceiling includes the final model turn and blocks an extra native grace
turn. It does not change Slack defaults, reasoning, fallback selection, or tool access.
The limit is part of the durable admission fingerprint, so changing it cannot silently
reuse a different run. This is a model-loop turn limit, not a USD or total-token cap;
provider-internal retries and delegated child work are not separate turns in this count.
The Codex app-server path cannot enforce this native-loop contract and rejects an
explicit limit instead of claiming one; the subscription-backed native provider loop
remains supported. Canary token accounting is a separate existing contract.

For Slack tables, the prompt contract requires plain Markdown pipe syntax with
a header and separator row. Hermes can then render the table as native Slack
blocks; fenced monospace tables are explicitly disallowed, with compact bullets
as the fallback for data that is too wide.

`/health.config.k2_agent_readiness` is deliberately stricter than
`mcp_mounted`. It verifies the `x-katailyst-repo: katailyst2` response header,
the runtime-pack and async Well start/get tools, an agent-bound `agent:cleo` pack, the
`paperclip_hermes` compatibility decision, active/online state, the applied
pack digest, resolved shared-doctrine refs/body size, and an actual durable Well
start plus immediate get. A legacy v1 bridge, broad/misbound token,
inactive pack, or unavailable well is named separately. Once the canonical pack
is verified, `contract_status` remains `pack_loaded` if only the optional Well
probe fails; `well_mode`, `well_status`, and
`well_outage_declared` carry that narrower truth.

K2 activation has two stages. Authenticated `GET /activationz` returns the
versioned `agent_host_activation_readiness.v2` contract and its exact 25
non-circular checks: hosted body, durable admission ledger, credentials,
dependencies, reviewed model-route contract, exact token-bound Cleo pack, and
host compatibility, without requiring Cleo to already be active. When K2
returns `activation.status=offline`, `isOnline=true`, and a reviewed,
curated/published, agent-bound, host-compatible, revision-valid pack, Hermes may
install that exact preactivation brain so Slack can produce the missing proof.
Health stays degraded, `/readyz` and the external run hook stay closed, and the
bounded watcher continues polling. K2 can then activate the agent; the watcher
repeats `agents.runtime_pack` with `requireActive:true`, installs it, proves the
async Well door, and starts Hermes. If the canonical active pack succeeds but
the independent Well probe times out, Hermes keeps that K2 brain and starts
with a visible optional-enrichment advisory, and retries K2 on ordinary Slack
turns instead of replacing the current doctrine with a bundled fallback. That
optional timeout does not fail whole-agent health or the hosted run door because
K2 handoffs already carry mission context and can read exact refs directly.
During a declared K2 transport outage, Cleo may start from the reviewed bundled
fallback, but the same bounded watcher stays alive. When K2 recovers it installs
the canonical pack in place, clears the stale outage receipt, and Hermes detects
the managed pack epoch on the next message so existing Slack conversations adopt
the new SOUL and doctrine without losing their history or restarting the socket.
The complete optional `shellConfig.persona.style` is installed in SOUL's
Writing style section alongside the short voice label. K2 owns that guidance;
the host does not summarize, truncate, or copy it into a local template. Later
pack refreshes replace it, and packs without style keep the original layout.
Both activation stages carry `agent_host_runtime_inputs.v1`: a stable digest of
the model ladder, reasoning, pinned Hermes runtime, active K2 pack, toolsets, and
MCP mounts. Presentation-only fields such as portrait, card copy, display name,
owner tuning, and deploy SHA are intentionally excluded, so visual edits cannot
deactivate a working body.
`GET /readyz` is the stricter post-activation receipt: canonical pack applied,
Slack socket live, primary model ready, durable ledger ready and the Hermes run
API reachable; `optionalChecks.k2_well_enrichment_callable` preserves the
independent Well readback without misclassifying the working agent as offline.

Authenticated `GET /slack-identityz` performs fresh Slack `auth.test` and
`bots.info` reads and returns `slack_agent_identity.v1`: the stable workspace,
app, bot and bot-user IDs plus scope checks. K2 uses this when the Slack token
already lives on the hosted body, so owner verification never requires copying
that token into a second vault. The endpoint sends no message and exposes no
credential.

## The plan door: every Katailyst agent on the ChatGPT plans

Alec chose on 15 Nov 2026 that every Katailyst agent asks his ChatGPT plans first, then the Vercel
AI Gateway, then OpenRouter. This server holds the plan sign-ins (`hermes auth add openai-codex`,
one per account), so it also answers model calls for Katailyst's own runner (`plan_door.py`):

| Route | What it does |
|---|---|
| `POST /plan/v1/chat/completions` | One OpenAI chat-completions call (tools, JSON schema, `reasoning_effort` / `reasoning.effort` passthrough) answered on a plan |
| `POST /plan/v1/chat/completions/single-attempt` | A private call returns the same JSON or SSE plan receipt after at most one upstream submission. A timeout or refusal ends that attempt. Older deployments return 404 on this path. |
| `POST /plan/v1/responses` | One OpenAI Responses API call (`input`, `instructions`, tools, `text`, `reasoning_effort` / `reasoning.effort` passthrough) answered on a plan |
| `GET /plan/v1/models` | The models the signed-in plan offers, from Codex's own list (kept ten minutes) |
| `GET /plan/v1/accounts` | How many plan accounts are signed in, how many can answer now, and each one's state and sign-in expiry (by position, never by email) |
| `POST /plan/v1/oauth/start` | Starts a browser PKCE S256 ChatGPT sign-in challenge (15-minute TTL, bounded pending store) without returning `code_verifier` |
| `POST /plan/v1/oauth/exchange` | Exchanges the pasted callback URL or authorization code at OpenAI, atomically adds or deduplicates the seat in `$HERMES_HOME/auth.json`, invalidates the `/models` cache, and returns the redacted accounts summary |

Subscription replies keep the requested route in `model` and `plan.model`. When the provider identifies its model or reasoning effort in the finished response, the receipt also includes `plan.providerModel` or `plan.providerReasoningEffort`. Each field is independent. A missing field means the provider did not supply a usable value.

Each route needs `Authorization: Bearer $HLT_PLAN_DOOR_TOKEN`. The door asks the Codex Responses
endpoint with the credential pool's current account. An account that answers 402 or 429, reports a
usage limit mid-answer, or is refused by name with a 403, rests until the reset time the plan gives
and the next account is asked, so the plans are used one after another (Hermes' fill-first order).
A 401 first refreshes that account's sign-in and asks it once more. A 403 page from the edge rests
nobody: it is about this server's address, not an account. If a seat stalls before returning headers
or its first SSE event past `PLAN_DOOR_FIRST_TOKEN_TIMEOUT_S` (default `5.0`s), that seat enters a
short in-memory cooldown (`degraded`) and the call fails over to the next healthy seat without
hanging for 60 seconds; once the first SSE event arrives, long-thinking calls keep the full 300s
budget. At most 24 plan calls run at once by default (`PLAN_DOOR_CONCURRENT_CALLS`, clamped `4..64`),
in their own lane so `/health` never waits behind them; a call past capacity is answered `503 door_full`
and goes to the Gateway, without resting the plans. Incoming `reasoning_effort` (or `reasoning.effort`)
is validated and clamped to the model's Codex vocabulary (`low`..`max` for `gpt-6.2-astra` and
GPT-6.x models), and omitted cleanly when not sent.

The sign-ins live in `$HERMES_HOME/auth.json` on the `/data` disk, so a deploy or restart keeps
them. Hermes refreshes an account only when it is about to use one, and fill-first leaves the later
accounts idle for days, so a keeper thread checks every six hours and refreshes any sign-in that
runs out within three days; one that cannot be refreshed shows as `signed_out` on
`/plan/v1/accounts` and in the log. Another account is added either from Katailyst's Service keys page
via `POST /plan/v1/oauth/start` + `POST /plan/v1/oauth/exchange` (browser PKCE sign-in) or with
`hermes auth add openai-codex` in the server's shell, and joins the rotation on the next call with no
restart or deploy. Any status other than 200 tells Katailyst to
use its Gateway for that call: 404 for a model the plan does not offer, 429 when every account is
resting, 502 when the plan errs. A stream request is answered once the plan has finished, so a
failure is always a status code and never a cut stream. Temperature, top-p and token limits are
dropped because the plan refuses them. Message text never reaches a log.

The door spends no money: the plans are flat monthly plans, capped at their price while each
account's "let apps use credits" and automatic credit purchases stay off (ChatGPT Settings, Usage).

## K2 hosted-agent contract

All routes below require `Authorization: Bearer $OPENCLAW_HQ_HOOK_TOKEN`.

- Before `POST /hooks/agent`, K2 persists the deterministic wrapper id
  `run_<katailyst_run_id UUID without hyphens>` and its same-origin status URL.
- `POST /hooks/agent` durably admits the exact K2 run/session before calling
  Hermes, then returns HTTP 202 with that wrapper `{runId, statusUrl}`. Exact
  retries return the same receipt and never create a second provider run.
  `metadata.katailyst_agent_ref` may be `cleo` or `agent:cleo`; K2 forwards
  whichever spelling its caller used.
- Hermes runs one API mission at a time (`max_concurrent_runs: 1`). A mission
  that arrives while Cleo is busy is answered `queued`, not failed: Hermes'
  429 comes before it creates a run, so the claim goes back in line. Each K2
  status poll moves the oldest waiting mission forward, and the time it waited
  comes out of its `timeoutSeconds`. The line lives in memory because the
  ledger stores no mission text, so a waiting mission fails plainly when Cleo
  restarts (an exact K2 replay re-queues it with a fresh budget), when the
  line next moves after K2 has not polled it for 45 seconds, or when the wait
  leaves under half its budget (30 seconds at most). Nothing reaches the model
  in any of those cases.
- `GET /hooks/agent/runs/{runId}` reads the durable wrapper ledger and, once
  bound, the native Hermes run. Only `completed`, `failed` and `cancelled` are
  terminal; `waiting_for_approval` stays nonterminal. Terminal output and usage
  are bounded, secret-redacted, and persisted across wrapper restarts.
- Nobody can answer a Hermes approval card on a K2 run, so a poll that sees
  `waiting_for_approval` denies every pending card for that run, whatever
  raised it. This is the `approvals.unattended_mode: deny` posture Hermes
  intends for `api_server` runs; plugin effect approvals already resolve that
  way, but the gateway's `HERMES_EXEC_ASK` routes flagged shell commands to a
  card. The model hears the action was refused and finishes its reply. Only
  runs in this wrapper's ledger are affected.
- The wrapper dispatches to Hermes' loopback-only `/v1/runs` surface. It does
  not synthesize a second agent loop, does not post into Slack, and retains
  Hermes' normal model and session behavior.
- K2 runs get Slack's workbench minus `UNATTENDED_EXCLUDED_TOOLSETS`
  (`render_config.py`): terminal, code execution, browser, computer, cron,
  clarify, delegation, image and speech generation. Unattended, each of those
  needs an approval or a question nobody can answer, or a screen the host
  lacks. Reads, files, skills, `read_spillover` and every MCP server stay. The
  per-run instructions also tell Cleo to answer in her first turn, with no
  tool calls, when the request holds everything the answer needs.
- `timeoutSeconds` is the hard end-to-end provider budget. The per-run system
  instructions cap retrieval at 25%, reserve time for the requested final, use
  K2-selected context refs directly, and allow at most one focused recovery
  search. Because K2's handoff already carries the canonical mission reading
  and selected refs, `hook:k2:*` API runs skip the plugin's second automatic
  Wishing Well draw; ordinary Slack turns start one idempotent async draw and
  give the model its exact run handle and server-requested poll interval instead
  of blocking the model loop. Compact registry search remains the fallback when
  the durable Well tool pair is not available.
- Before that surface may emit `run.completed`, the HLT overlay reconciles each
  factual business count, rate, dollar value, and percentage against the
  current request and successful current-run tool results. Explicitly labelled
  future targets and arithmetic with grounded operands remain valid;
  unsupported facts end as `run.failed` with no answer output. The per-run
  agent then closes its owned SQLite session so `ended_at` and `end_reason`
  cannot remain null after terminal work.
- Source-authored `question` labels count alongside machine metric keys;
  every table column retains its row label. A bare backward reference such as
  “the 0 is the product fact” is counted separately only after an earlier
  reconciled claim. It cannot introduce a new metric or value. HTTP status
  descriptions are not business counts. These deterministic checks catch
  numeric mismatches; they are not proof of semantic accuracy, matching
  populations/windows, or overall answer quality. Agents still reconcile
  those against the source and surface unreadable values honestly.
- This deterministic gate belongs specifically to the hosted `/v1/runs`
  boundary used by K2. Direct Slack gateway delivery does not traverse this
  route and must not be described as covered by this gate.

The ledger moves monotonically through `queued -> dispatching ->
provider_bound -> terminal`. A restart before `dispatching` can safely resume;
a lost response after that boundary is surfaced as nonterminal `unknown` with
`provider_admission_ambiguous` and is never automatically redispatched. K2 must
poll `statusUrl` and terminalize its run from that receipt. Treating the initial
202 as completed is a control-plane bug, not a successful Cleo run.

Slack uses one native `chat.startStream` response for the whole turn. The host
seeds it immediately with a short acknowledgement; polished model commentary
then extends that same append-only stream with human-readable progress, and the
turn-final answer seals it exactly once. Raw tool progress, commands, paths,
provider warnings, logs, and private reasoning remain off. The model does not
use a Slack send tool to duplicate its own response.

## Browser workbench containment (4 November 2026)

The native browser workbench is quarantined by default. `HLT_COMPUTER_SURFACE_ENABLED=1`
is the only opt-in; absent, false, or any other value keeps all dashboard, handoff,
session and native socket routes unregistered. Slack and the authenticated run API
remain separate. Deploying expires all in-memory computer sessions.

Do not re-enable the workbench until the affected credentials are retired and its
file/config/environment/terminal access is isolated from runtime secrets. A file-path
filter alone cannot provide that boundary because terminal and WebSocket paths can
reach the same process. Keep the central K2 encrypted key store; do not distribute
its credentials into a general-purpose agent computer.

## Open an agent's computer

Choose **Open computer** on the agent's K2 profile. K2 checks the teammate,
then the host exchanges a single-use ticket for a browser session. The
browser opens `/computer/chat` with an HttpOnly cookie.

A separate computer for an inline agent keeps the conversation in K2.
On a qualified host, match `HLT_AGENT_REF` to the installed agent and active
K2 revision, `HLT_COMPUTER_HOST_REF` to its registered internal system and
`HLT_AGENT_PUBLIC_ORIGIN` to its own HTTPS origin. Register
`/computer/activationz` on that origin for the K2 readiness check. Only the
separate `HLT_COMPUTER_HOOK_TOKEN` authenticates this check and the handoff.
K2 redeems the ticket at `https://katailyst.com/api/agents/computer/handoff/consume`.
A fallback to a bundled persona or a stale pack blocks access. The shared
image still needs to boot the chosen agent. No host is enabled by this code.

The browser workbench is deliberately the real pinned Hermes UI, not a reduced
admin page: Chat/TUI, sessions, models, MCP, skills, browser work, usage, and
approvals stay available. Its web and TUI bundles are built from the exact
`HERMES_REF`, and the container build fails if either native surface is absent.
The build and shipped TUI use Node 24 LTS with npm 12.0.2; the Python host uses
3.13, the newest line allowed by Hermes' `>=3.11,<3.14` requirement. Both base
images are pinned by digest. Dashboard and TUI JavaScript compile on the
builder's native architecture; a separate target-platform stage supplies Node
and npm to the final Python image. Only compiled JavaScript/assets cross that
architecture boundary. The reviewed `web_dependency_security.patch` updates
the pinned upstream manifests and lockfile before `npm ci`; it fixes the
Browserslist, baseline mapping, Colord, sanitize-html, and Vitest advisory
chains without replacing the retained runtime or upgrading unrelated majors.
The final image retains the same corrected manifests/lockfile as its bundles.
SQLite is independently pinned to stable **3.53.4**: the target-platform build
verifies the official source archive's SHA3-256 before compiling the shared
library. The final Python process must report that exact version and source ID,
with JSON, FTS5, RTree, and both HLT ledgers passing offline runtime assertions.
This avoids inheriting Bookworm's older SQLite through an otherwise current
Python image. No database schema or live journal migration is performed.
Both HLT ledgers use `hlt_sqlite.py`, require FULL synchronization on every
connection, and close their owned connections after each operation. Older local
runtimes retain rollback journals for fresh databases; an existing WAL database
requires an officially fixed SQLite version before application work can proceed.
The guard never downgrades a live WAL database or guesses a locked journal mode.
Hermes remains at the compatible August 31
`29112bef099274229cadff79cdff7bf7b99c4b77` release: the September 7 release
includes the two final-stream reconciliation fixes, but 15 of our 16 preexisting overlays
no longer apply after upstream moved the gateway and tool execution code.
In particular, the K2 prompt read lock, numeric grounding, per-surface run
budgets, independent Codex-profile refresh, and managed Slack session/model
controls still require a port. Retain these contracts when changing the pin.

Cleo now uses the owner-selected paid Astra route through OpenRouter. This is
an explicit routing change, not an inference that a managed Codex account has
Astra entitlement. The existing subscription compatibility overlay remains:
it reads the account's live Codex catalog, scopes cache entries by token
fingerprint, and excludes Astra from stale local fallback metadata.

The Linux image still runs `assert_codex_astra.py` against the actual patched
methods with synthetic accounts and network responses. It covers denied/hidden
catalog entries, account-specific context provenance, reasoning normalization,
and picker aliases. Those compatibility assertions do not prove the current
OpenRouter route; rollout must include a bounded native Cleo run whose observed
provider/model and durable output agree. Existing OAuth grants are neither
copied nor refreshed as part of this switch.
The outer K2 session gate covers both HTTP and WebSocket traffic; a deploy simply
expires the local session and the profile button opens another one.

The native dashboard declares the exact public host, so authenticated browser
WebSockets are not mistaken for forbidden non-loopback clients. Its TUI uses
`127.0.0.1:$PORT` on the same listener for the existing `/api/ws` gateway and
`/api/pub` event publisher. These two root aliases accept only direct loopback
peers with a loopback Host header and no forwarded attribution; ordinary browser
traffic still enters through `/computer` and the K2 cookie/origin gate. Keep
`PORT`, the native binding, and these aliases aligned: a rendered sidebar alone
does not prove that Chat or its live event feed works.

For Cleo, `HLT_AGENT_PUBLIC_ORIGIN` is the exact HTTPS origin used by the handoff
(production: `https://hlt-hermes.onrender.com`). It must match Cleo's
`computerTargetOrigin` in K2. `OPENCLAW_HQ_HOOK_TOKEN` remains server-only and
is shared with K2's logical `hlt_hermes_hook_token` binding; neither value enters
the browser URL or response body.

The checked-in manifest uses Slack's current Agent View and Agent Sessions.
Pinned Hermes handles `app_home_opened`, `app_context_changed`, active-view
context, threadless suggested prompts, and `agent_session_stopped`. Stop first
confirms the exact model/tool task has ended, then suppresses every late frame
and returns the native session to active without another message. Native task
cards remain off by default because
ordinary work belongs in the one response stream; they are reserved for
genuinely structured multi-step work after a focused lifecycle proof. The Home
tab also remains disabled because this runtime does not publish a Home view.
File delivery and rich Block Kit answers are supported; Canvas creation is not.

The canonical K2 runtime pack is installed at boot. Turns use `registry.get`
at card or concise depth first and load a full body only when needed; fetching
the runtime pack again or opening several full registry bodies just burns the
working context without adding authority.

K2 `registry_get`, `tool_search`, `tool_describe`, `tool_execute`, and the
`read_spillover` reader keep their native schemas directly visible through
`tools.tool_search.always_loaded`. All other MCP/plugin capabilities stay
progressively discoverable. The native assembly overlay only promotes tools
already granted to the session; it does not change dispatch, approvals or
child scope. Existing bridge calls remain valid after a restart. A `tool:*`
registry ref is a K2 capability, not a native Hermes tool name: describe that
ref through K2, then execute it with its authored inputs. The PostHog `exec` bridge follows
its live CLI contract: `search`, one `info`, optional field-level `schema`, then
`call --json`.

An entity, registered tool, or authoritative source already named in a request
is a resolved route, not a cue for another discovery sweep. One shared tool
agreement is injected for substantive Slack and hosted turns, separately from
the soul and without duplicating it in the permanent transcript. Cleo executes
known inputs immediately or describes the exact capability once. Standard Nursing Mastery funnel pulses use
the HLT-org `tool:nm-analytics-readout` for the current 7-day and 28-day
decision readout, with `days:7` and `days:28` and the bounded key set
`humans,walk_started,email_given,applications`. The response keeps the requested
unfenced 7d/28d Slack table, measured zeroes, and explicit unreadable states. Raw PostHog remains
available for deeper custom behavior analysis, but do not reconstruct the
standard readout from it when the governed tool reports a gap.

Boot narrowly refreshes the known September 3 persistent PostHog skill's
standard-readout and Slack-table passages. Its custom procedures, references,
and learned additions remain intact; unchanged/newer text is not replaced.

An MCP result over 16,000 characters is kept in full under Hermes' durable
spillover store and replaced in the prompt by a short preview. Tool descriptions
use a complete call/input-schema preview when it fits within 8K characters;
duplicated output schemas remain in the original file. This retains all authored
input definitions, examples, readiness, and action requirements, without spending
a model turn parsing output-contract detail before the tool can be called.
Slack and
delegated API runs can page their own saved results with the session-bound
`read_spillover` byte cursor. Use `view:"schema"` to page a larger complete input
contract; never treat a truncated input schema as complete. For K2's escaped
JSON envelopes, pass `view:"body"`
to recover decoded `body_md`/`body`/`markdown` text, then follow `nextOffset`
with the same view. The reader follows the known `result`/`structuredContent`
and `tool.execute.output` envelopes. For K2's compact transport projection,
it reads the fixed `content[0].text` sibling rather than its pointer metadata;
no JSON path or expression is evaluated. Each page stays bounded; body decoding
reads at most 1 MiB
of source and larger results remain available through raw byte pages. This
avoids one-line JSON truncation without Python, shell execution, or relaxing
effect approvals. An absent body is reported as absent, not replaced by the
metadata preview. Session ownership and spillover-directory checks apply on
every surface. Prefer this byte reader over line-based `read_file` for escaped
JSON. Never retry a denied command through an equivalent tool.
The API agent sees the saved handle in `<persisted-output>` and calls the
directly visible `read_spillover({"handle":"<saved path>","view":"body","offset":0,"limit":8000})`.
Continue with the returned `nextOffset` while `hasMore` is true. The native
dispatcher supplies the session ID; the model cannot select another session
or inbox through tool arguments. This grants no new AgentMail access.
`/health.config.mcp_result_size_chars` and `/health.config.tool_search` expose
the deployed limits. Automatic Hermes background review is disabled for this
managed agent: K2 owns durable learning, and replaying a finished Slack turn
through more model calls cannot update the user-owned skill anyway.

One-to-one DMs belong to the agent the teammate opened. Channels and group DMs
require a fresh native Slack mention; every explicitly named Victoria, Lila,
Julius, or Cleo is invited to answer, while unmentioned agents stay silent. The
human-invited participant set remains admitted for ordinary unmentioned human
follow-ups in that thread. A later explicit human mention replaces and may
narrow the set. Bot-authored replies never inherit, replace, or expand human
participation—even if they mention another agent. Edits never reopen the choice. A
hash-pinned local roster is the bounded v1 fallback until K2 publishes a typed
roster projection. Every decision is written privately to
`$HERMES_HOME/slack-agent-lead.sqlite3` as
`slack_agent_lead_decision.v1`; retries and restarts hit the durable tombstone
before typing or model work, and no message text is recorded.
Native slash and message-form control commands keep their local Hermes session
semantics; they already address one installed app and do not enter arbitration.
Nonparticipant personas in this image, such as Brian, remain outside this
four-agent Slack election.

`/health.config.hermes_upstream_ref` exposes the immutable Hermes runtime SHA
baked into the image. The image build also asserts that `codegraph.context`
registers as `mcp__codegraph__context`, pinning the exact invalid-tool failure
that previously escaped as a raw Slack error.

A URL without its token still mounts, unauthenticated — `/health` lists those
under `config.mcp_without_token` so a half-set pair is visible rather than
silently degraded. All three of codegraph, gpt-researcher and katailyst2 now
reject unauthenticated calls, so a missing token there means a dead tool.

## Applying Cleo's reviewed Agent View manifest

[`slack-app-manifest.yaml`](./slack-app-manifest.yaml) is the complete remote
manifest, not a patch. Committing it does not change the installed Slack app;
the steps below are the separate live migration. Updating to Agent View is
one-way in Slack.

Before applying it, run
`uv run python services/agent/validate_slack_manifest.py`. This read-only local gate
checks the schema version and the source/runtime seam: Cleo's identity, Agent
View starters, writable Messages tab, supported events, OAuth scopes, and real
Hermes commands. Slack's `apps.manifest.validate` remains the generic remote
schema check and needs a short-lived app-configuration token; a bot token
cannot substitute for it.

1. Read authenticated `/slack-identityz` and `/health` first. Confirm the
   workspace, app, bot, `agent_ref`, deployed commit, and current OAuth grants.
2. In https://api.slack.com/apps open **Cleo → App Manifest → Edit**, replace
   the remote manifest with this file, review the Agent View warning, and save.
   The API equivalent is `apps.manifest.update`; it requires Cleo's app ID and
   an app-configuration token with `app_configurations:write` and replaces the
   whole manifest.
3. **OAuth & Permissions → Reinstall to Workspace** so the installed app gains
   any changed scopes/events. If Slack reissues the `xoxb-…` token, update only
   `SLACK_BOT_TOKEN` on the Render `hlt-hermes` service without logging it.
4. Deploy or restart from the exact merged commit. Re-read `/health` and
   `/slack-identityz`; require Slack auth, no missing core scopes,
   `assistant:write` among the granted scopes, the expected identity, and a
   connected gateway.
5. Use a private DM canary: open Cleo, confirm the Agent View description and
   starters, switch views once to exercise `app_context_changed`, and send one
   real read-only task. Expect an immediate acknowledgement, meaningful updates
   inside one evolving native stream, and the polished final sealing that same
   stream. Press Stop during a second task and require confirmed cancellation
   with no later output.

Official references: [Agent View and Agent Sessions](https://docs.slack.dev/changelog/2026/08/20/agent-updates/),
[app manifest fields](https://docs.slack.dev/reference/app-manifest/), and
[`apps.manifest.update`](https://docs.slack.dev/reference/methods/apps.manifest.update/).

## Turning an agent on (one-time, ~5 minutes)

Steps 1-3 need Alec's login. **Cleo's app already exists** — use the reviewed
Agent View migration above for her. This section is for a new agent app.

1. https://api.slack.com/apps → **Create New App** → **From an app manifest** →
   HLT workspace → paste [`slack-app-manifest.yaml`](./slack-app-manifest.yaml)
   → **Create**
2. **Basic Information → App-Level Tokens → Generate Token and Scopes**, scope
   `connections:write` → copy the `xapp-…` token
3. **Install App → Install to Workspace** → copy the **Bot User OAuth Token**
   (`xoxb-…`)
4. Render → `hlt-hermes` → **Environment**:
   - `SLACK_BOT_TOKEN` = the `xoxb-…`
   - `SLACK_APP_TOKEN` = the `xapp-…`
   - `SLACK_ADMIN_USERS` = your Slack user ID
   - `AGENT_ENABLE_GATEWAY` = `1`
5. Save. Render redeploys automatically.

### Connect the model route

Provision an inference-capable `OPENROUTER_API_KEY` through the existing secret
manager. `render_config.py` is the sole boot config writer; it takes the route
from Cleo's K2 record within its reviewed allowlist and otherwise runs
`openai/gpt-6-astra`. Model/fallback environment aliases do not override it.
Verify `/health.config.model_route_readiness`, then complete a bounded private
native run. Do not treat a 200 health response or an accepted key as proof of
model completion. Missing capacity must preserve the request, never choose
another model silently.

The existing Hermes subscription store remains available for a future reviewed
routing decision. It is not required by the Astra API route and must not be
copied, rotated, or repaired to make Astra readiness green.

Manual Codex logins are independent grants. During refresh, the pinned recovery
overlay reloads only the exact credential-pool row under Hermes' existing
cross-process lock; it never replaces that account with the singleton login.
If a concurrent refresh already persisted a new pair, it adopts that pair without
another refresh request. A terminal `refresh_token_reused` or `invalid_grant`
marks only the failed manual grant `dead`, so subsequent selection skips it.
Transient errors remain recoverable, and other profiles' quota/reset state is
unchanged. A dead grant needs a fresh native OAuth login, not a cooldown reset
or a copied refresh token from another running host. Profile row counts alone
do not establish distinct accounts or successful inference.

The image runs `assert_codex_terminal_refresh.py` against the actual patched
Hermes methods: eleven offline cases cover terminal/transient errors, exact-row
identity, concurrent refresh adoption, and unchanged singleton behavior. This
small assertion needs no provider, credentials, model call, or full test suite.

## Smoke

```bash
curl -s https://hlt-hermes.onrender.com/health | jq
```

Read the answer, not the status code — the service intentionally stays up (HTTP
200) even when the agent is down, so you can see *why*. `liveness.ok` proves the
HTTP supervisor answered; `readiness.ready` independently requires the exact
model ladder, selectable profiles, active K2 runtime, and Slack transport:

### Fleet monitor and real canary

Boot installs three idempotent native Hermes jobs through `cron.jobs`, without
writing the cron store by hand or re-enabling the retired product briefs:

| Job | Schedule | Work | State |
| --- | --- | --- | --- |
| `hlt-fleet-readiness-cleo-v1` | Every five minutes | Read local `/health`; no model | **Retired 2026-09-07** |
| `hlt-fleet-release-cleo-v1` | Daily 15:20 UTC (default container timezone) | Read Hermes stable release and exact commit metadata; no model/build/update | **Retired 2026-09-07** |
| `hlt-fleet-daily-canary-cleo-v1` | Daily 14:45 UTC (default container timezone) | One read-only K2 identity task, authenticated Grok 4.6/high | **Retired 2026-09-07** |

`install()` still owns all three definitions and upserts them every boot, but
`cron_seed.RETIRED_JOB_NAMES` now pauses all three first — they were the
#agent-logs noise the owner named on 2026-09-07 (the canary delivered a whole
model reply daily; readiness had no daily ceiling; the release check posted its
wrapped "Cronjob Response" block daily for an upstream release openclaw-hq's own
watch already covers at most weekly). `install()` never writes `enabled`, so the
pause survives deploys. Bring any of them back with `hermes cron resume
<job-id>`; ids are at `/health.config.fleet_checks`.

**No job this repo installs still posts to Slack on a clock.** The three product
briefs and all three fleet checks are paused; Cleo keeps the cron workbench, so
a job someone creates deliberately is the only scheduled voice left.

**Nothing now watches this service's health from outside it.** Retiring the
readiness check removed the only automated `/health` watcher; the receipt at
`$HERMES_HOME/fleet/readiness.json` stops refreshing, so `gate()` reads stale
and would answer `wakeAgent: false`. If an external monitor is wanted, that is
a deliberate decision to make somewhere other than this channel.

**The daily canary verifies K2 plus Cleo's authenticated backup, not her primary.**
Codex's subscription wire rejects output caps, so only this explicitly budgeted
retired job uses Grok. It stays paused on deployment and is not proof of the
current Astra primary. Ordinary Slack/API work uses Astra/high. Any future
reactivation must review this historical canary route first. The installer receipt at `/health.config.fleet_checks.canaryRoute`
records this distinction; scheduled success is not evidence of primary health.

All three deliver only to `slack:C0BH5997USK` (`#agent-logs`) — they would, if
resumed. Health and release
scripts emit only changed findings or recovery, retrying failed native delivery.
A red observation exits successfully so native cron keeps its five-minute
cadence. Receipts live under `$HERMES_HOME/fleet/`; native cron retains job
execution, model usage, and delivery history. Installation status is visible at
`/health.config.fleet_checks`. A paused managed job stays paused on deployment.

Treat `liveness.ok: true` as HTTP/process availability and `readiness.ready: true`
as full readiness. `readiness.servingReady` requires Slack, K2, and a reviewed
working route. `redundancyReady` means the configured policy is satisfied;
`redundancyRequired: false` makes the current no-backup policy explicit.
The readiness receipt names each non-model check under
`readiness.checks` and carries the runtime-only activation digest under
`readiness.runtimeProof`. The compatibility check `primary_model_profile_ready`
means the configured primary credential can serve. Pool and fallback checks
are satisfied when the current policy does not require them. If a reviewed
Codex route is configured with no OpenRouter fallback behind it, its three selectable profiles remain a separate
redundancy requirement; a stale login flag cannot satisfy it. With OpenRouter
in the fallbacks, one signed-in plan is enough. The `vercel/` step needs
`AI_GATEWAY_API_KEY` set on the service in the Render dashboard, like
`OPENROUTER_API_KEY`. No route uses an OpenAI API key. `k2_activation_ready` also remains
false while the reviewed preactivation brain is serving Slack, so liveness and
useful degraded service never masquerade as completed K2 activation.

The daily canary is budgeted in code: at most four provider attempts, 1,200
cumulative output tokens, 64,000 cumulative input tokens (cached input included),
and a native 120-second run budget. Before a request, serialized UTF-8 bytes
reserve a conservative input-token allowance; after a response, Hermes' actual
cache-inclusive usage replaces that request's reservation. This is not an exact
Grok tokenizer and not a 64KB aggregate byte limit: a 42KB request reporting 12K
input tokens leaves 52K tokens available for the next conservative reservation.
An attempt without input usage retains its reservation, even if a later attempt
has a usage receipt. The small `scheduled_run_budget.patch` passes opt-in job
limits into Hermes and clamps each provider request, including retry boosts.
Unknown usage retains its reservation instead of authorizing another attempt.
Budgeted jobs disable the transport's internal stream retry and model fallback;
budget exhaustion is recorded as failure, never an empty successful reply.
The existing mission-context hook uses the canary's supplied record instead of
starting an additional paid wishing-well draw outside that budget.
The fixed identity lookup supplies the exact native `registry_get` bridge call
and `card` format, avoiding redundant tool discovery; budget rejection logs
contain numeric diagnostics only.
These limits affect only jobs carrying `hlt_run_budget`, not normal Slack/API
work. No custom model runner, copied credentials, or GitHub Actions is involved.
Keep a separate ordinary Slack acceptance receipt for acknowledgement latency,
streaming, thread continuation, and Stop: a scheduled K2 read does not prove
those interactive behaviors. Version detection never triggers an upgrade.

| `mode` | Meaning |
|--------|---------|
| `readiness_gateway` | Gateway not requested. Expected before step 4. |
| `gateway` | The agent is running. `gateway.uptime_seconds` climbs. |
| `gateway_down` | Requested but not running. `status: degraded`, and `gateway.stopped_reason` / `last_exit_code` say what happened. |
| `gateway_k2_brain_unavailable` | The active, bearer-bound Cleo runtime pack was not applied. |
| `gateway_k2_wrong_server` | The endpoint answered but did not identify itself as Katailyst2 (usually the legacy v1 bridge). |
| `gateway_k2_outage_fallback` | K2 declared a service/transport outage, so the reviewed bundled snapshot is running visibly degraded. |
| `gateway_k2_context_unavailable` | The canonical brain is active but the mission-time wishing well is unavailable. |
| `gateway_k2_context_plugin_missing` | The pack is active but Hermes did not load the one-turn K2 hook. |
| `gateway_external_dispatch_unavailable` | Slack can run, but the K2 hook bearer/run bridge is not configured. |
| `gateway_web_search_degraded` | The selected web backend is missing its credential or installed SDK. |
| `gateway_model_fallback_degraded` | Primary can answer, but at least one configured recovery route is positively unavailable. |
| `gateway_model_route_contract_degraded` | The process is alive but its configured route is not exactly the boot's selected route (K2's reviewed order, or the Astra default) at high reasoning. |

Check `config.mcp_mounted` lists the configured servers,
`config.mcp_without_token` is empty, `config.slack_auth.auth_ok` is true, and
`config.slack_auth.missing_core_scopes` is empty. Then DM the bot a real task
and confirm it delivers the result or artifact rather than just describing its
tools.

**Adversarial check:** from a non-admin account, confirm `/model` is refused.
Capable tools remain available; unattended external effects still require the
configured approval policy.

## Troubleshooting

| Symptom | Cause |
|---------|-------|
| `mode: gateway_down`, `cli_present: false` | Image built without the CLI. The build fails loudly on this now, so it means an old image is live — redeploy. |
| `mode: gateway_down`, repeated `last_exit_code` | Crash loop; the supervisor stops after 5 attempts and leaves the reason in `stopped_reason`. Check Render logs. |
| `gateway_slack_auth_failed` | Slack rejected the installed bot token. Reinstall/update the bot token. |
| `gateway_slack_scopes_missing` | The token works, but live OAuth grants are missing a core channel/DM/file scope named in `/health`. |
| Answers but knows nothing about the estate | Check `config.mcp_mounted` and `config.mcp_without_token`. |
| Anyone can run `/model` | `SLACK_ADMIN_USERS` is unset. |
| Astra primary unavailable | Inspect `openrouter_key_present`, `openrouter_key_kind`, and the primary route readiness. Repair the existing provisioned inference-key connection, then prove one bounded native run. Do not replace it with another model. |
| Old Codex or Grok route appears | The managed config or Slack overlay is stale. Verify the deployed revision and generated config; subscription login does not repair an Astra route. |
| Stored subscription credentials are unavailable | Historical OAuth diagnostics remain supported, but these credentials are outside the current Astra route and do not block its readiness. |

## Retired recurring briefs

Boot no longer creates the three legacy jobs `nm-monday-brief`,
`nm-board-health`, and `nm-product-owner-work`. Before the gateway starts, it
reads the durable Hermes cron store, writes the exact matching records once to
`$HERMES_HOME/cron/retired/nm-legacy-briefs-before-retirement.json`, and pauses
each job by ID. It never deletes jobs or run history. If the source record or
recovery export is unreadable, it pauses nothing. To restore one intentionally:

```bash
hermes cron resume <job-id>
```

## Repairing Cleo's scopes when `/health` names a gap

Do not infer installed scopes from an old template or this README. Read
`config.slack_auth` first. If `scopes_known` is true and
`missing_core_scopes` is non-empty, add the named scopes to the Cleo app.

https://api.slack.com/apps → **Cleo** → **OAuth & Permissions** → add bot scopes:

```
app_mentions:read  channels:history  channels:read  chat:write  commands
files:read  files:write  groups:history  groups:read  im:history  im:read  im:write
mpim:history  mpim:read  users:read  reactions:read  reactions:write
assistant:write
```

Then **Reinstall to Workspace**, and confirm **Event Subscriptions** has
`app_mention`, `app_context_changed`, `app_home_opened`, `message.im`,
`message.channels`, `message.groups`, `message.mpim`. If the bot token changes
on reinstall, update `SLACK_BOT_TOKEN`.
