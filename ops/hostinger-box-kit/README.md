# Hostinger Box Kit (`KAT-783`)

One repeatable setup for giving each HLT agent (and two or three missions-only helpers) its own Hostinger KVM 2 computer from the single `services/agent` Hermes image.

## Security & runtime boundaries

- **Zero-Raw-Key:** Never store raw OpenAI, Anthropic, OpenRouter, or ElevenLabs keys on the VPS. Containers authenticate only with scoped Katailyst MCP tokens (`KATAILYST2_MCP_TOKEN`), the central HLT Plan Door token (`HLT_PLAN_DOOR_TOKEN`), and the shared `/hooks/agent` token (`OPENCLAW_HQ_HOOK_TOKEN`).
- **Dashboards behind Tailscale only:** `docker-compose.yml` binds agent ports strictly to `127.0.0.1`. `Caddyfile` exposes HTTPS publicly only for `/health`, `/readyz`, `/activationz`, and `/hooks/agent*` and returns `404` on everything else.
- **Hermes pin:** Keep `HERMES_UPSTREAM_REF` at `v0.23.6+` / `v1.0.4+` (past CVE-2026-140425).
- **Slack cutover stays explicit:** Keep `MAIN_AGENT_SURFACE=missions` and `MAIN_ENABLE_GATEWAY=1` so the agent serves Katailyst `/hooks/agent` missions and passes `/readyz` without touching Slack until `KAT-787` moves Slack conversations over.

## Specialized Profiles

- **Application Delivery Specialist (`profiles/delivery-specialist/`):** Co-hosts Relay (`agent:delivery-specialist`) plus three bounded `missions` helpers (Pre-Mapper Scout, Stuck-Filing Investigator, Receipt Auditor) backed by `bundle:hr-ats-delivery-playbook` (`KAT-1015`).

## 5-minute setup from Alec's Mac

1. **Point DNS** for the box (for example `cleo-box.hltcorp.com` or `lila-box.hltcorp.com`) at the Hostinger VPS IPv4 address.
2. **Copy the kit and harden the box:**
   ```bash
   ssh root@<vps-ip> "mkdir -p /opt/hlt-box"
   scp -r ops/hostinger-box-kit/* root@<vps-ip>:/opt/hlt-box/
   ssh root@<vps-ip> "bash /opt/hlt-box/harden.sh"
   ```
3. **Write scoped tokens (never raw provider keys):**
   - Populate `/opt/hlt-box/.env` from `.env.example` (`chmod 600 /opt/hlt-box/.env`).
   - Populate `/etc/hlt/heartbeat.env` (`chmod 600`) with `HLT_SYSTEM_CODE=<katailyst-system-code>` and `KATAILYST_HEARTBEAT_TOKEN=<scoped systems.write token>`.
4. **Boot the main agent (plus optional helpers):**
   ```bash
   ssh root@<vps-ip> "cd /opt/hlt-box && docker compose up -d"
   # With helpers:
   ssh root@<vps-ip> "cd /opt/hlt-box && docker compose --profile helpers up -d"
   ```
5. **Verify HTTPS `/health` and `/fleet#hosts`:**
   ```bash
   curl -fsS "https://<BOX_DOMAIN>/health" | python3 -m json.tool
   ssh root@<vps-ip> "/usr/bin/python3 /opt/hlt-box/heartbeat.py"
   ```
