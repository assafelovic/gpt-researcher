# Application Delivery Specialist Box Profile (`agent:delivery-specialist` / `KAT-1015`)

Deploys **Relay** (`agent:delivery-specialist`) plus three bounded `HLT_AGENT_SURFACE=missions` helper containers on an existing Hostinger KVM 2 box (recommended: **`julius-scout`**, \$0 extra hosting) or a dedicated KVM 2 host.

## What Runs on This Box

| Container | Local Port (Tailscale-only) | Role | Skills & Tools Loaded |
| :--- | :--- | :--- | :--- |
| `hlt-delivery-specialist` | `127.0.0.1:8090` | Lead coordinator (`agent:delivery-specialist`) | `bundle:hr-ats-delivery-playbook` |
| `hlt-delivery-premapper` | `127.0.0.1:8091` | Proactively pre-maps top active unmapped hospitals BEFORE the first nurse applies | `kb:hr-ats-system-cards`, `kb:hr-hospital-system-quirks`, `tool:browserbase-stagehand` |
| `hlt-delivery-investigator` | `127.0.0.1:8092` | Triages stalled applications (>2h) across Doors 1–7 & Track A/B SMS recovery | `playbook:hr-seven-door-routing`, `skill:ats-situation-*`, `prompt:nurse-fast-track-sms` |
| `hlt-delivery-auditor` | `127.0.0.1:8093` | Reconciles portal receipts, confirmation emails, Concierge screenshots, and USPS webhooks into The Vault | `playbook:hr-seven-door-routing`, `skill:ats-situation-concierge-and-white-envelope` |

## Zero-Raw-Key Security Guarantees

- **Zero raw provider keys on disk:** Every Browserbase/Stagehand, Vault MCP, SMS, and Lob/PostGrid action routes through Katailyst MCP using per-container revocable `KATAILYST2_MCP_TOKEN` credentials.
- **No public dashboard ports:** Ports `8090–8093` bind exclusively to `127.0.0.1` and stay reachable over Tailscale only (the root `Caddyfile` routes only `main-agent:8080`, `helper-1:8081`, and `helper-2:8082` unless explicit Caddy routes are added).
- **Single source of truth:** All discoveries, escalations, and verified receipts write straight into **The Vault** (`Hiring systems`, `Applications`, `Today`, `Employer record`) — zero separate dashboard.

## 5-Minute Deployment onto `julius-scout`

```bash
# 1. Create the profiles folder and copy the profile onto the hardened Hostinger box
ssh root@<julius-scout-ip> "mkdir -p /opt/hlt-box/profiles"
scp -r ops/hostinger-box-kit/profiles/delivery-specialist root@<julius-scout-ip>:/opt/hlt-box/profiles/

# 2. Append scoped Katailyst MCP + hook tokens to /opt/hlt-box/.env (chmod 600)
#    using ops/hostinger-box-kit/profiles/delivery-specialist/.env.example
#    (HLT_PLAN_DOOR_TOKEN is inherited from the base /opt/hlt-box/.env)

# 3. Start Relay + its 3 bounded helpers alongside existing services
ssh root@<julius-scout-ip> "cd /opt/hlt-box && docker compose -f docker-compose.yml -f profiles/delivery-specialist/docker-compose.override.yml --profile delivery-specialist up -d"

# 4. Verify local readiness & Katailyst heartbeat
ssh root@<julius-scout-ip> "for p in 8090 8091 8092 8093; do curl -fsS http://127.0.0.1:\$p/readyz && echo; done"
ssh root@<julius-scout-ip> "/usr/bin/python3 /opt/hlt-box/heartbeat.py"
```
