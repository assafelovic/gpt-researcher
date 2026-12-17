# GPT Researcher — AGENTS.md

> Agent orientation for this repo. **Read this BEFORE making changes.** This is the
> AGENTS.md spec (agents.md, formalized 2025) — the de-facto agent README adopted
> by Cursor, Claude Code, OpenAI, Sourcegraph, Factory.

**Read it before you remove it (Alec, 27 Nov).** Before you delete, fold, close, archive or merge away anything (files, code, branches, Board plans and posts, Library blocks, docs, data), read each in full with what sits around it. A title, date, count or "nothing uses it" is not reading. Once it is read and finished, clean it up and say why; until then, leave it.

**Lead by being informed (Alec, 27 Nov).** "The only way you can lead things is if you understand what they are." Before substantial work, draw the Well several times in a row, a different question each time (the task, the audience, who does it best, the method, past mistakes), and open what fits. Read the files and tree around the change in full, the recent commits and the Board, then plan and make the call. No waiting to be told, no swinging on a guess. His bar, in his words: `prompt:twelve-out-of-ten-add-on`.

**Never hand Alec a step without its link and clicks (Alec, 3 Dec).** "Don't ever give me a thing to do without a link and clear instructions." Anything you ask him to do, a decision card and each option on it included, carries in that same message: why it is needed, the direct link to the exact page, each click in order with the button's real name, and what he will see when it worked. Open the page yourself first so the names are real. When an option means he must act afterwards, its steps go on the card or in the message beside it, never in another thread or doc. If you can't give all of that, you aren't ready to ask him. When you do ask, file the step that same turn in his Katailyst **Waiting on you** list with `board.ask_human` (`to: "alec@hltcorp.com"`, the same links and button names), so every ask waits for him in one place.

## Shared work

Keep substantive work visible on the [Logbook](https://katailyst.com/board).
Read `board.inbox` with your identity, repo, files and tags; reuse a thread for the plan,
ownership, checkpoints, PRs, changelog and proof. Lead with a short `summary`, retaining full
research and artifacts underneath. Claim likely collisions; claims are advisory. Tags and
working habits are agent-evolved. Stable essentials live in maintained agent entrypoints
and linked guidance; timely bulletins and broadcasts live on the Board. Recheck at useful
work boundaries; a saved post does not prove delivery or response. Tiny reads need no post.
`agent_doc:agent-board-working-together` owns the practice. If K2 is unavailable, retain a
local handoff, continue authorized work and reconcile when access returns.

For hosted agents, update the canonical K2 runtime-pack guidance and the maintained outage
fallback when needed. `grounding.py` generates the live AGENTS file; do not patch that output.

## What this repo is

Research orchestration lane + **Mastery Brain / Mastery Research** team
surface. Synced with upstream `assafelovic/gpt-researcher` (check with
`git rev-list --left-right --count upstream/main...HEAD`). Used for deep
customer/competitive research and for nontechnical teammates to ask
capability questions across the estate.

**Start here (operators + agents):** [`docs/usage/START-HERE.md`](docs/usage/START-HERE.md)
— one screen: what it is, four doors, Auto scope, module map, smoke.

PRD: `docs/prd/mastery-brain.md`. UI tabs: Ask / Audience / Codebase /
Library / Vision / Changelog / Roadmap. Code scope reads `CODEGRAPH_MCP_*`
(hlt-codegraph on Render: current code of six repos, refreshed daily); the
GitHub MCP fallback was removed on 8 Nov 2026 because its token was dead. Sidecars:
`services/codegraph/`, `services/agent/` (`render.yaml`). Tracked corpora
under `my-docs/`: `vision/`, `audience/` (voice-of-nurse quote bank + briefs),
`recruiting/` (generated nursingmastery.com content inventory —
`scripts/build_recruiting_inventory.py`), `design/` (Refero notes). All load
as hybrid-research context via `DOC_PATH`.

### HLT module map (do not dump new logic into one file)

```
backend/server/hlt_extensions.py      auth · readiness · MCP presets · prepare_research_request · install()
backend/server/hlt_gather.py          /gather · one web lookup and a numbered search result list for Katailyst
backend/server/hlt_scope_inference.py Auto scope (heuristics → optional FAST_LLM tiebreak)
backend/server/hlt_brain.py           /api/brain/* estate context, library, Linear
backend/server/hlt_media.py           Cloudinary for the media scope
backend/server/hlt_text.py            shared tokenizer / stopwords
mcp_server/tools.py                   MCP tools (default scope="auto")
mcp_server/automation_research.py     strict executor/routes/readback · blocking compatibility + async jobs · no delivery
mcp_server/automation_research_contracts.py  versioned HTTP/K2 contract · identity · capacity/deadline config
mcp_server/automation_research_store.py      durable SQLite admission · queue · lease/fencing receipts
```

Leaves never import `hlt_extensions`. New Brain/tab work goes in
`hlt_brain.py`; new Auto signals go in `hlt_scope_inference.py`; the router
stays the thin compose point.

## Where it sits in the HLT ecosystem

This repo is one of HLT's sibling repos that share the **Katailyst registry** as their capability
brain. The estate map is katailyst2's
[`ESTATE.md`](https://github.com/Awhitter/katailyst2/blob/main/ESTATE.md).

Sibling repos: `katailyst, sidecar, mastery-publishing, multimedia-mastery,
engage, jobs, forum-template, agent-canvas, brand-design-lab,
evidence-based-business, gpt-researcher, mastra, paperclip,
research-team`.

## Tools available in this repo (auto-discovered via `.mcp.json`)

Drop into this repo with Claude Code / Cursor / any MCP client and the
following servers auto-mount from `.mcp.json`:

1. **`katailyst`** (HTTP, hosted) — Katailyst2, the registry. Start each session with
   `katailyst.start`; then `registry.search`, `traverse`, `tool.describe`/`tool.execute`,
   `memory.query`/`memory.write`.
2. **`multimediaMastery`** (HTTP, hosted) — image / video / TTS generation.
   Live at `multimediamastery.vercel.app/api/media/v1/*`. Default image model:
   FAL nano-banana-2. Cloudinary upload server-side.
3. **`gpt-researcher`** (HTTP, hosted) — HLT-hosted GPT Researcher MCP server.
   URL: `https://hlt-research-mcp.onrender.com/mcp`.
   Auth: `Authorization: Bearer ${GPTR_MCP_TOKEN}`. Tools:
   `deep_research`, `quick_search`, `write_report`, `get_research_sources`,
   `get_research_context`; resource: `research://{topic}`. Owner's manual:
   `docs/usage/owners-manual.md`.

Katailyst’s Mastery Research shortcut uses `POST /gather`. It saves one quick
summary with the public links supplied to the model, in the same order. The
links describe search inputs. The summary remains a synthesis. A search with
no usable sources skips the model and returns no findings. The provider
issues a response_id for each completed request, even an empty one. Keep the source
list and summary on the same search when updating this adapter.

Standalone browser UI (`gpt-researcher-ui`, formerly on Vercel) was **retired
30 Nov 2026**: human and agent research runs through **Katailyst**
(`https://katailyst.com`) backed by `hlt-research-mcp.onrender.com/mcp` and
`hlt-research-api.onrender.com`. Upstream `frontend/nextjs` remains in the repo
for upstream sync compatibility (`lib/brainTabs.ts` stays the single tab
registry if ever run locally).

Under the ask box sits a **suggestion strip**: three example questions with a
control to cycle to the next three. The bank comes from
`GET /api/brain/suggestions` (`backend/server/hlt_suggestions.py`), built by
filling curated templates with live nouns — Linear shipped issues, the weekly
content-inventory sweep, ranked nurse pain points, the code graph's repo list —
so it cannot go stale the way the old hardcoded chips did. Every entry pins the
scope it needs, which is what makes its label honest: explicit scope beats Auto
in `prepare_research_request`. The same endpoint feeds Brian's Slack suggested
prompts, so there is one bank, not two.

Ask keeps **Auto** visible as the only always-on control; the eight scope
toggles (Deep web, Nurse voice, Recruiting, QBank, Media, Code, Registry,
Metrics), the Fast/Balanced/Deep depth picker and the
Standard/Top 1% mode picker (top1 injects the cross-industry
winners → mechanisms → rhymes → audience-verification doctrine) all fold behind
one `Advanced` disclosure whose summary reports what is in force. Auto is on by
default and pins nothing: `backend/server/hlt_scope_inference.py`
infers the scopes a query needs (heuristics, then one FAST_LLM tiebreak for
weak signals, never `qbank`/`firecrawl`, never an unready integration), and the
phase rail shows what auto-fired and why. Pinning any toggle leaves auto mode.
MCP `deep_research`/`quick_search` default to the same `scope="auto"`; REST
`/api/quick_search` stays web-only by design. Toggles are browser-safe
metadata; `hlt_extensions.prepare_research_request` expands presets
(codegraph/GitHub/Katailyst/Apify/QBank), `hlt_media` handles Cloudinary,
and `hlt_brain` owns `/api/brain/*`. Live runs render a Plan/Search/
Read/Write phase rail (`components/brain/ResearchProgress.tsx`); raw agent
logs are collapsed by default.

Research memory: finished reports persist to `REPORT_STORE_PATH`
(`/var/data/reports.json` on the Render disk) and are searchable at
`/api/brain/library` (Library tab). Run completion persists server-side
(`server_utils.handle_start_command`) and sends a `report_complete`
websocket message — pipelines like deep research don't stream `report`
chunks, so this is what delivers the final answer to the UI; the browser
then upserts the same research_id with its richer orderedData. `prepare_research_request` injects the
top related prior reports into new runs (disable per-request with
`hlt_research_scope.memory: false`). Explicit MCP `scope="none"` disables
prior-report lookup as well as automatic estate scope, so report metadata is
not appended to its external search query. Web `quick_search` forwards the
configured per-query result limit to the retriever and caps returned results
before optional summarization. This is a result-count limit, not a spending cap.

Strict MCP research can carry a typed `source_policy`: exact required URLs and
allowed domains are admitted before retrieval, normalized into a durable
`source_manifest.v1`, and returned on source/context/image readback. A strict
report is not accepted because its prose says PASS. Its citations must match the
manifest and a separate evidence-judge call must pass; otherwise the draft is
retained with `publishable=false` and a quality receipt. Strict runs require the
remote Firecrawl scraper. A failed first report closes the run; a later rejected
custom-prompt revision cannot replace an already accepted artifact.
Markdown citations use the actual link destination, including reference links;
formatting and URL-shaped link labels do not establish source identity. Bare
URLs remain supported. Parsing a valid citation never overrides the evidence judge.
The judge receives complete admitted source text when the selected set fits its
48,000-character evidence budget. Larger sets use bounded relevant excerpts with
source offsets and explicit completeness metadata; omitted text is not evidence.

Automation-compatible research uses the authenticated routes on the MCP host.
`POST /automation/research/v1` remains the blocking compatibility call. New
work should use `POST /automation/research/jobs/v1/start`, then pure reads at
`GET /automation/research/jobs/v1/{request_id}/status` and `/result`. Their
provider operations are `mastery_research_start` (idempotent effect),
`mastery_research_status` (read), and `mastery_research_result` (read). The
automation modules accept only the versioned strict contract, bind each
`request_id` to one canonical payload hash and stable external research ID,
then persist the request before spawning work. The durable store admits a
bounded configurable running set and FIFO queue. Every execution lease gets a
distinct core run ID, generation, heartbeat, and deadline, so a stale or
canceled attempt cannot overwrite the new winner. The service starts its
recovery drainer at boot; status and result remain pure reads and never mutate
the store. Terminal result readback includes the full normalized brief, accepted
report, evidence, quality, cost, frozen contract/source snapshot provenance,
and a provider-neutral `knowledge.refine.preview` handoff carrying
`upstream_execution_receipt.v1`. Oversized reports are explicitly withheld
from inline K2 handoff with a typed locator. The facade may research and write
the local report artifact; it does not call K2, publish, message, deliver, or
write Airtable.

Model routing: HLT prefers Vercel AI Gateway, with OpenRouter an allowed
alternative. Use `vercel:<provider>/<model>` for `FAST_LLM`, `SMART_LLM`,
`STRATEGIC_LLM` and `EMBEDDING`, with a dedicated `AI_GATEWAY_API_KEY`.
The `vercel` provider pins `https://ai-gateway.vercel.sh/v1` and refuses
credential/endpoint overrides; missing Gateway credentials fail closed.
When `HLT_PLAN_DOOR_TOKEN` is configured on internal HLT services (`hlt-research-api`,
`hlt-research-mcp`), eligible `vercel:openai/*` chat calls try Alec's `$0/call` ChatGPT
Plan Door (`gpt_researcher/llm_provider/plan_door_client.py`, default `HLT_PLAN_DOOR_URL=https://hlt-agent-plans.onrender.com/plan/v1`)
first after `validate_gateway_options`, failing open to Vercel AI Gateway on any refusal,
limit, or error; embeddings (`memory/embeddings.py`) and explicit ZDR/non-OpenAI calls stay
strictly on Gateway.
Operator proxy and SDK organization/project settings remain separate; use the
presence-only deployment preflight in `docs/usage/START-HERE.md`.
It does not read a direct OpenAI/Anthropic credential or silently switch to
OpenRouter. An explicit `SOURCE_JUDGE_PROVIDER` must use `vercel` too, or be
unset so the judge inherits the smart model route. Confirm the exact model IDs
in Gateway's live catalog, qualify chat and embeddings, then deploy and read
back a saved research result before claiming the hosted service has migrated.
Upstream direct-provider adapters remain available for upstream compatibility;
they are not approved HLT deployment routes.

Scraping stack: `SCRAPER=firecrawl` (Firecrawl API) is the production scraper
and `RETRIEVER=firecrawl,mcp` runs web search on the same Firecrawl plan via
the HLT-added `firecrawl` retriever (`gpt_researcher/retrievers/firecrawl/`);
Tavily remains supported but is off in prod (plan limit exhausted). Deep web
and Audience scopes also mount Apify's hosted MCP (`https://mcp.apify.com`)
when `APIFY_TOKEN` is set; Audience/Recruiting scopes force Firecrawl
scraping when configured. QBank scope prefers a dedicated `QBANK_MCP_URL`
partner-API MCP and falls back to the Katailyst tool path. Roadmap and
Changelog tabs pull live Linear data (projects + recently completed issues,
5-minute cache) when `LINEAR_API_KEY` is set, falling back to seed entries.

Automation: `.github/workflows/audience-sweep.yml` (Mondays) runs a deep
audience-scoped report against the hosted API, refreshes the recruiting
content inventory, and opens a PR into `my-docs/audience/`; it needs the
`API_AUTH_KEY` and `FIRECRAWL_API_KEY` repo secrets.
`.github/workflows/upstream-sync.yml` (Mondays) merges
`assafelovic/gpt-researcher` main into a `sync/upstream-*` branch, runs the
HLT test suite, and opens an AI-reviewable PR (with conflict markers
committed when the merge conflicts).

Katailyst registry: this service is registered as the tier-1 capability
`tool:http-api-https-gpt-researcher-api-production-up-railway-app-post-report`
(name "Mastery Research (GPT Researcher)", staged, org-shared). Re-register or
amend with `scripts/katailyst_mcp.py` + `scripts/katailyst_capability.md`.

Research services: `hlt-research-api` (starter) and `hlt-research-mcp`
(standard) run on Render from the repo-root `Dockerfile` (`render.yaml`; moved
from Railway on 19 Oct 2026). Both research services use the explicit Vercel
Gateway route for chat and embeddings; follow the model-routing instructions
above and verify current hosted settings before changing them.

Render sidecars: `hlt-codegraph` runs on the standard plan (gitnexus analyze
OOMs on 512MB) with a 20GB disk at `/data`; boot reindex runs in the
background so the port binds immediately. The second sidecar runs the selected
HLT agent (`services/agent/`, 5GB disk). Production currently selects **Cleo**,
the Nursing Mastery product-owner facilitator; see `services/agent/README.md`.

Codegraph refreshes serialize through a filesystem lock, preserve cached source
and graph indexes when disk cleanup cannot recover headroom, and report failures
without making public liveness fail. `/health` carries only generic warnings;
authenticated `/readiness` owns repository/commit truth. Never infer recovered
indexes from HTTP 200 alone. See `services/codegraph/README.md` for recovery proof.

**Naming:** Cleo is the current agent. "Hermes" is only the upstream runtime we
embed (NousResearch hermes-agent) — never the agent's name. `agent:hermes` in
Katailyst2 is the fleet orchestrator persona, a different thing entirely. The
Render service keeps the hostname `hlt-hermes` because Render cannot rename in
place; that hostname is infrastructure, not identity.

Agent internals: `health_gateway.py` is the main process because the Hermes
gateway reaches Slack over Socket Mode and never binds a port — it would fail
Render's health check as PID 1. That module installs grounding
(`grounding.py`), renders `$HERMES_HOME/config.yaml` from env
(`render_config.py`), supervises `hermes gateway` as a child, and serves
`/health`. Do not add config keys by hand: `render_config.py` is the only
writer and `tests/test_agent_boot.py` pins the schema. `/health` reports
observed state (`gateway.running`, `config.mcp_mounted`), so treat
`status: degraded` / `mode: gateway_down` as a real outage even though the HTTP
code stays 200.

Cleo's model order comes from her Katailyst2 record
(`policies.routing.modelRoute`), checked against the reviewed allowlist in
`render_config.py`; with none, the boot runs `openrouter/openai/gpt-6-astra`
at high reasoning and says so loudly. The managed Slack override reads the
same boot-written `config.yaml`; resumed sessions must not restore an older
model. Each finished Slack/API reply is reported to K2 (`agents.run.record`).
Readiness is provider-aware: an API key does not need an OAuth profile pool.
Preserve native subscription grants and retired schedules. A deployment is
proved by a bounded native run with observed model and durable output, not
credential presence or a catalog entry alone.

The K2 pack's optional `shellConfig.persona.style` is the complete authored
writing guidance, distinct from the short voice label. `grounding.py` installs
it in the managed SOUL file and refreshes it with the rest of the canonical
pack. Preserve it in full; do not replace it with copied local prose.

The Codex recovery overlay preserves native credential ownership: manual OAuth
grants refresh from their exact persisted pool row, not the singleton login.
Terminal refresh failures mark only that manual grant dead; real quota cooldowns
and other accounts remain intact. Keep the dependency-free eleven-case assertion
green when advancing the Hermes pin. Dead grants need fresh native login; never
clear quota limits or copy another host's single-use refresh token as a repair.

The native dashboard is quarantined by default for every agent.
`HLT_COMPUTER_SURFACE_ENABLED=1` is required to register any computer/handoff/socket
routes; do not re-enable before secret isolation and incident credential retirement
are qualified. Slack and the run API remain independent. When enabled, the dashboard
mounts at `/computer` behind the K2 browser session. For a dedicated host see
[the identity and readiness checks](services/agent/README.md#open-an-agents-computer).
Its declared public hostname admits authenticated remote WebSockets; its TUI
dials the same listener on `127.0.0.1:$PORT` using the native `/api/ws` and
`/api/pub` aliases. Those aliases are direct-loopback-only and reject forwarded
attribution. Preserve that separation, and prove both Chat and sidebar events
when changing the dashboard mount or upstream pin.

Dashboard/TUI compilation uses the Docker builder's native platform. The final
image must copy Node/npm from the separate target-platform runtime stage, never
from that compiler stage. The pinned upstream dependency-security overlay must
apply cleanly before `npm ci`; preserve its manifest/lock agreement when
advancing the runtime pin.

The agent image owns its Python-linked SQLite separately from the distro:
verify the pinned official source hash, build for the target platform, and keep
the actual library/source-ID and two-ledger runtime assertions green. Both HLT
ledgers share `hlt_sqlite.py`; retain FULL synchronization, deterministic
connection closure, and refusal to use an existing WAL database on an
unqualified older SQLite. Never live-downgrade a journal to make a check pass.

At boot, the K2 runtime pack is the canonical identity and doctrine while the
Wishing Well is an independent task-context probe. If the pack succeeds and
the Well times out, keep and run the K2 pack with context readiness shown as
degraded; never replace a current canonical brain with bundled fallback solely
because the optional context probe was slow.

If boot starts from `bundled_outage_fallback` during a declared K2 transport
outage, keep the activation watcher running after the Slack gateway starts. A
successful recovery installs the canonical pack in place and clears the stale
outage reason. The pinned Hermes prompt-refresh overlay treats the K2 pack's
managed source marker as a cache epoch, so an existing Slack conversation picks
up the new SOUL and doctrine on its next turn without restarting the socket or
discarding history.

Slack uses one native evolving stream per turn. Open it immediately with a short
acknowledgement, add polished human-readable progress there whenever useful,
and seal it once with the final. Keep raw tool names, commands, paths, provider
warnings, private reasoning, and separate progress bubbles out of Slack.
The pinned image backports Hermes' post-v0.21 content-verified finalization
fixes: a stale delivery flag or ephemeral draft must never suppress the real
final. Keep both upstream patch assertions green when advancing the pin.

K2 runtime-pack rows with `linkType: product_binding` are inline product
context, not `registry.get` targets. Cleo should reason from that supplied
summary and use a real `hub:*` ref for retrieval. External API runs go one
at a time so they cannot double the worker set beside Slack. A mission that
arrives while one runs waits in an in-memory line that K2's status polls move
forward; it is never failed for Hermes' busy 429. `/health.resources`
reports cgroup headroom and per-process RSS as advisory telemetry only.

Cleo's bounded fleet jobs are installed through the native Hermes scheduler by
`services/agent/fleet_durability.py`: five-minute non-model health, daily
metadata-only Hermes release detection, and one budgeted K2 identity canary in
`#agent-logs`. `fleet_run_budget.py` and its pinned scheduler overlay enforce
the opt-in canary limits; ordinary Slack/API work is unaffected. Legacy briefs
stay paused. Runtime observations retain cadence even when service redundancy
is degraded, and no release check starts a build or GitHub Actions run.

Five rules that exist because each was once a silent no-op:

1. **Capability and effect permission are separate.** `platform_toolsets.slack`
   gives Cleo the practical web, file, code, browser, computer, schedule, media,
   and MCP workbench needed to finish work; unattended K2 runs get the same
   minus the tools that would need an approval or a screen
   (`UNATTENDED_EXCLUDED_TOOLSETS`). The K2 context hook asks only at the
   real outward or irreversible boundary: send, publish, spend, delete,
   credential/access change, or protected production change.
2. **Company facts go in `services/agent/grounding/shared/AGENTS.md`** and
   agent-specific routing in `services/agent/grounding/<agent>/AGENTS.md`, loaded from
   `terminal.cwd`. Not `MEMORY.md` — that is ~2200 chars, frozen per session and
   agent-writable.
3. **Hermes reads memory from `$HERMES_HOME/memories/MEMORY.md`** (plural dir,
   fixed filenames). An earlier seeder wrote `$HERMES_HOME/memory/*.md` and
   nothing ever read it.
4. **External `/v1/runs` answers reconcile factual business metrics before
   completion.** `services/agent/hlt_numeric_grounding.py` accepts numbers only
   from the current request, successful current-run tool results, or arithmetic
   with grounded operands. The HLT upstream overlay blocks unsupported claims
   as `run.failed` before `run.completed`, and closes the per-run agent so its
   SQLite session has a durable `ended_at` and `end_reason`. This is an API
   boundary guarantee for K2-hosted runs; direct Slack gateway delivery does
   not pass through it. Source-authored question labels and table row labels
   survive reconciliation; bare backward references require an earlier
   reconciled claim and are reported separately. A passed numeric check is
   not proof that populations, windows, or narrative conclusions are correct.
5. **Keep frequent tools direct and the broad catalog progressive.** Config
   `tools.tool_search.always_loaded` exposes K2 registry get/search/describe/
   execute and the result reader without extra native discovery. All other
   MCP/plugin tools remain searchable; session scope and old bridge calls are
   unchanged. K2 `tool:*` refs are not native tool names. Shared ephemeral
   calling guidance covers Slack and API without editing the soul. MCP results over 16K remain on
   the durable disk behind a bounded, session-bound `read_spillover` page
   reader on both Slack and API runs. Use `view:"body"` for K2 JSON envelopes
   and its returned byte cursor to recover full body text; do not execute
   Python or shell merely to decode an already-saved result. All reader
   views preserve session ownership and directory boundaries. Lowering the
   active-context payload must not remove practical reading capability.
   Tool descriptions surface complete input contracts inline when small;
   larger contracts use `view:"schema"`. Output-schema bulk stays in the
   saved original, not ahead of the inputs needed to call the capability.
   The managed agent's automatic background review stays off because K2 owns
   durable learning.

AI observability: HLT-hosted GPT Researcher emits Langfuse observations when
`LANGFUSE_PUBLIC_KEY` and `LANGFUSE_SECRET_KEY` are configured. `/health`
reports redacted configuration under `observability.langfuse`; prompt/output capture
stays off unless `LANGFUSE_RECORD_IO=true`.

The API's public `GET /health` is local liveness: service/version/deploy marker
and redacted observability configuration. It must not scan the corpus or call
Codegraph or other dependencies. Use authenticated `GET /api/hlt/readiness` for
integration status and its summary. A green liveness response does not certify
research readiness; verify both surfaces when releasing a backend change.

## Rules of engagement

1. **Katailyst first** — for any task that decomposes into multiple facets,
   call `discover` against the registry before assuming what's available.
   Many things you might want to build already exist as skills, KBs, prompts,
   playbooks, rubrics, schemas.
2. **Upstream-compatible changes only** — this is an external community repo,
   not an HLT-owned product codebase. Prefer configuration, deployment wrappers,
   docs, hosted MCP registration, and isolated HLT modules over broad edits to
   upstream files. If a change belongs upstream, keep it small enough to PR
   cleanly or document it as an overlay.
3. **No stale docs** — if you change behavior that this AGENTS.md describes,
   update this file in the same commit.
4. **Registry counts rule** — when surfacing a count from the registry,
   use `registry_capabilities` full-scope (System + Org merged). Don't quote a
   single-slice number as "the" count.
5. **Status lifecycle** — registry entities use `staged → curated → published →
   deprecated → archived`. There is **no `draft` status**. Run-step statuses
   are `pending, running, completed, failed, skipped` (no `blocked`).

## Read first (in order)

1. [`docs/usage/START-HERE.md`](docs/usage/START-HERE.md) — operators and agents
2. `README.md` — human-facing overview
3. `pyproject.toml` and `frontend/nextjs/package.json` — stack and scripts

## Inspecting the live system

- **Registry health:** the `katailyst` server in `.mcp.json` is Katailyst2
  (`https://katailyst.com/mcp`, Bearer auth); `ops.health` reports its health.
  Katailyst v1 is retired.

## Keeping this file true

This file is maintained by hand. When a change alters what an agent here must know, edit it in the same PR.
How this repo fits the other HLT systems lives in Katailyst's
[`ESTATE.md`](https://github.com/Awhitter/katailyst2/blob/main/ESTATE.md) and its systems registry.
