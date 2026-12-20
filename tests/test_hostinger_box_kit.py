"""Validation tests for KAT-782 (universal agent boot) and KAT-783 (Hostinger Box Kit)."""

from __future__ import annotations

import importlib.util
import json
import sys
from pathlib import Path

import yaml

REPO_ROOT = Path(__file__).resolve().parents[1]
KIT_DIR = REPO_ROOT / "ops" / "hostinger-box-kit"
AGENT_DIR = REPO_ROOT / "services" / "agent"


def _load_module(name: str, path: Path):
    spec = importlib.util.spec_from_file_location(name, path)
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_render_config_supports_any_agent_ref_missions_surface_and_plan_door(tmp_path):
    render_config = _load_module("render_config_kat782", AGENT_DIR / "render_config.py")

    env = {
        "HLT_AGENT_REF": "agent:lila",
        "HLT_AGENT_SURFACE": "missions",
        "OPENCLAW_HQ_HOOK_TOKEN": "hook-secret",
        "HLT_PLAN_DOOR_URL": "https://hlt-agent-plans.onrender.com",
        "HLT_PLAN_DOOR_TOKEN": "door-secret",
    }
    selection = render_config.resolve_model_route(
        {
            "primary": "hlt-plans/openai/gpt-6.3-astra",
            "fallbacks": ["openai/gpt-6.2-astra", "xai/grok-4.7"],
        }
    )
    assert selection["source"] == "katailyst2"
    assert selection["provider"] == "hlt-plans"
    assert selection["model"] == "openai/gpt-6.3-astra"
    assert selection["fallbacks"] == [
        {"provider": "openai-codex", "model": "gpt-6.2-astra"},
        {"provider": "xai-oauth", "model": "grok-4.7"},
    ]

    summary = render_config.render(env=env, home=tmp_path, model_selection=selection)
    assert summary["agent_ref"] == "agent:lila"
    assert summary["agent_surface"] == "missions"
    assert summary["plan_door_configured"] is True

    written = yaml.safe_load((tmp_path / "config.yaml").read_text(encoding="utf-8"))
    assert "slack" not in written["platforms"]
    assert written["platforms"]["api_server"]["enabled"] is True
    assert written["custom_providers"] == [
        {
            "name": "hlt-plans",
            "base_url": "https://hlt-agent-plans.onrender.com/plan/v1",
            "api_key": "${HLT_PLAN_DOOR_TOKEN}",
        }
    ]
    raw_yaml = (tmp_path / "config.yaml").read_text(encoding="utf-8")
    assert "door-secret" not in raw_yaml
    assert "hook-secret" not in raw_yaml


def test_hostinger_box_kit_files_enforce_zero_raw_key_and_public_route_isolation():
    compose_raw = (KIT_DIR / "docker-compose.yml").read_text(encoding="utf-8")
    compose = yaml.safe_load(compose_raw)
    services = compose["services"]
    assert {"main-agent", "helper-1", "helper-2", "caddy"}.issubset(services.keys())

    # Never inject the shared .env wholesale into every container via env_file.
    assert "env_file:" not in compose_raw
    # Never point Box Kit defaults at the suspended legacy Render service.
    assert "hlt-hermes.onrender.com" not in compose_raw
    assert "https://hlt-agent-plans.onrender.com/plan/v1" in compose_raw

    # Agent containers bind exclusively to 127.0.0.1 (dashboards stay Tailscale-only).
    for name in ("main-agent", "helper-1", "helper-2"):
        ports = services[name]["ports"]
        assert all(str(p).startswith("127.0.0.1:") for p in ports), f"{name} exposes non-loopback port"

    caddy_raw = (KIT_DIR / "Caddyfile").read_text(encoding="utf-8")
    caddy = "\n".join(
        line for line in caddy_raw.splitlines() if not line.lstrip().startswith("#")
    )
    assert "/health" in caddy
    assert "/hooks/agent" in caddy
    assert "respond 404" in caddy
    assert "3000" not in caddy and "vnc" not in caddy.lower()

    env_example = (KIT_DIR / ".env.example").read_text(encoding="utf-8")
    assert "MAIN_ENABLE_GATEWAY=1" in env_example
    assert "hlt-hermes.onrender.com" not in env_example
    assert "HLT_PLAN_DOOR_URL=https://hlt-agent-plans.onrender.com/plan/v1" in env_example
    for forbidden in ("OPENAI_API_KEY=", "ANTHROPIC_API_KEY=", "OPENROUTER_API_KEY=", "ELEVENLABS_API_KEY=", "STRIPE_SECRET_KEY="):
        assert forbidden not in env_example

    harden = (KIT_DIR / "harden.sh").read_text(encoding="utf-8")
    assert "00-hlt-hardening.conf" in harden
    assert "PasswordAuthentication no" in harden
    assert "ufw default deny incoming" in harden
    assert "unattended-upgrades" in harden


def test_heartbeat_calls_system_heartbeat_directly_and_catches_jsonrpc_errors():
    hb = _load_module("hostinger_heartbeat", KIT_DIR / "heartbeat.py")
    payload = hb.build_heartbeat_payload(
        system_code="hostinger-vps-1827549",
        health={"reachable": True, "status": "ok", "mode": "missions_gateway"},
        containers=["hlt-main-agent", "hlt-box-caddy"],
    )
    assert payload["params"]["name"] == "system.heartbeat"
    assert payload["params"]["arguments"] == {
        "code": "hostinger-vps-1827549",
        "status": "healthy",
    }

    docker_only = hb.build_heartbeat_payload(
        system_code="hostinger-vps-1703044",
        health={"reachable": False, "status": "unreachable"},
        containers=["hermes-agent-p1ta-hermes-agent-1"],
    )
    assert docker_only["params"]["arguments"] == {
        "code": "hostinger-vps-1703044",
        "status": "healthy",
    }

    # JSON-RPC HTTP 200 errors and MCP tool errors must both fail closed.
    assert hb._mcp_body_has_error('{"jsonrpc":"2.0","id":1,"error":{"code":-32602,"message":"bad"}}') == "jsonrpc_error"
    assert hb._mcp_body_has_error('{"jsonrpc":"2.0","id":1,"result":{"isError":true}}') == "mcp_tool_error"
    assert hb._mcp_body_has_error('{"jsonrpc":"2.0","id":1,"result":{"content":[{"type":"text","text":"ok"}]}}') is None


def test_health_readyz_and_activationz_support_missions_surface_and_non_bundled_fail_closed(monkeypatch):
    monkeypatch.syspath_prepend(str(AGENT_DIR))
    health_gateway = _load_module("health_gateway_kat782", AGENT_DIR / "health_gateway.py")

    # Non-bundled agents (e.g. Lila) never claim bundled_outage_fallback during K2 outages.
    health_gateway.BOOT.clear()
    health_gateway.BOOT.update(
        {
            "agent": "lila",
            "agent_ref": "agent:lila",
            "agent_surface": "missions",
            "bundled_fallback_available": False,
            "brain_source": "bundled_outage_fallback",
            "runtime_pack_applied": False,
        }
    )
    assert health_gateway._k2_brain_can_serve({"outage_declared": True}) is False

    # Missions-only non-Cleo containers pass /health, /readyz, and /activationz without Slack.
    monkeypatch.setattr(health_gateway, "GATEWAY_ENABLED", True)
    monkeypatch.setenv("OPENCLAW_HQ_HOOK_TOKEN", "0123456789abcdef0123456789abcdef")
    health_gateway.BOOT.clear()
    health_gateway.BOOT.update(
        {
            "agent": "lila-helper",
            "agent_ref": "agent:lila-helper",
            "agent_surface": "missions",
            "runtime_lane": "hermes",
            "written": True,
            "brain_source": "katailyst2_runtime_pack",
            "runtime_pack_applied": True,
            "runtime_pack_activation": "active",
            "runtime_pack_preactivation": False,
            "runtime_revision_digest": "rev-1",
            "configured_model_route": [],
            "model_route_readiness": [],
            "web_search_readiness": {"available": True},
            "k2_agent_readiness": {
                "mounted": True,
                "bearer_present": True,
                "transport_ok": True,
                "runtime_pack_tool_listed": True,
                "runtime_pack_callable": True,
                "runtime_revision_ready": True,
                "runtime_revision_digest": "rev-1",
                "agent_bound_token": True,
                "identity_matches": True,
                "host_profile_compatible": True,
                "well_tool_listed": True,
                "well_callable": True,
                "activation_ready": True,
                "activation_status": "active",
                "server_matches_katailyst2": True,
            },
            "k2_context_plugin": {"installed": True, "enabled": True},
            "external_dispatch": {"configured": True},
            "agent_run_ledger": {"ready": True},
            "slack_agent_lead": {"local_agent_ready": True, "required": False},
        }
    )
    monkeypatch.setattr(
        health_gateway.supervisor,
        "snapshot",
        lambda: {
            "requested": True,
            "running": True,
            "process_id": 1234,
            "cli_present": True,
            "slack_adapter_available": False,
            "mcp_sdk_available": True,
            "slack_socket_connected": None,
        },
    )
    monkeypatch.setattr(
        health_gateway,
        "hermes_api_readiness",
        lambda: {"reachable": True, "status": 200},
    )
    monkeypatch.setattr(
        health_gateway,
        "authenticated_model_route_gate",
        lambda *_a, **_kw: {
            "ready": True,
            "contractReady": True,
            "primaryReady": True,
            "primaryRedundancyRequired": False,
            "primaryRedundancyReady": True,
            "fallbackRequired": False,
            "fallbackReady": True,
            "servingReady": True,
            "routes": [],
        },
    )

    payload = health_gateway.health()
    assert payload["status"] == "ok"
    assert payload["mode"] == "missions_gateway"
    assert payload["agent_ref"] == "agent:lila-helper"
    assert payload["agent_surface"] == "missions"
    assert payload["readiness"]["ready"] is True
    assert "slack_socket_connected" not in payload["readiness"]["checks"]
    assert payload["readiness"]["checks"]["external_dispatch_ready"] is True

    readyz = health_gateway.external_dispatch_readiness()
    assert readyz["ready"] is True
    assert "slack_adapter_available" not in readyz["checks"]

    actz = health_gateway.activation_readiness()
    assert actz["ready"] is True
    assert actz["agentRef"] == "agent:lila-helper"
    assert "channel_adapter_available" not in actz["checks"]


def test_delivery_specialist_profile_enforces_zero_raw_key_and_three_bounded_helpers():
    profile_dir = KIT_DIR / "profiles" / "delivery-specialist"
    compose_raw = (profile_dir / "docker-compose.override.yml").read_text(encoding="utf-8")
    compose = yaml.safe_load(compose_raw)
    services = compose["services"]
    expected = {"delivery-specialist", "delivery-premapper", "delivery-investigator", "delivery-auditor"}
    assert expected == set(services.keys())
    assert "env_file:" not in compose_raw
    assert "hlt-hermes.onrender.com" not in compose_raw
    assert "https://hlt-agent-plans.onrender.com/plan/v1" in compose_raw

    for name in expected:
        svc = services[name]
        assert svc["environment"]["HLT_AGENT_SURFACE"] == "missions"
        assert svc["environment"]["HLT_AGENT_BUNDLE_REF"] == "bundle:hr-ats-delivery-playbook"
        ports = svc["ports"]
        assert all(str(p).startswith("127.0.0.1:") for p in ports), f"{name} exposes non-loopback port"

    # Relative bind mounts in an override file resolve from the root `-f` dir (KIT_DIR).
    lead_volumes = services["delivery-specialist"]["volumes"]
    mission_mounts = [v for v in lead_volumes if "delivery-missions.json" in str(v)]
    assert len(mission_mounts) == 1
    host_source = str(mission_mounts[0]).split(":", 1)[0]
    assert (KIT_DIR / host_source).is_file(), f"Bind mount {host_source} does not resolve from {KIT_DIR}"

    env_example = (profile_dir / ".env.example").read_text(encoding="utf-8")
    assert "DELIVERY_LEAD_AGENT_REF=agent:delivery-specialist" in env_example
    for forbidden in (
        "OPENAI_API_KEY=",
        "ANTHROPIC_API_KEY=",
        "OPENROUTER_API_KEY=",
        "BROWSERBASE_API_KEY=",
        "LOB_API_KEY=",
        "TWILIO_AUTH_TOKEN=",
    ):
        assert forbidden not in env_example

    missions = json.loads((profile_dir / "missions.json").read_text(encoding="utf-8"))
    assert missions["agentRef"] == "agent:delivery-specialist"
    assert missions["bundleRef"] == "bundle:hr-ats-delivery-playbook"
    assert missions["guardrails"]["zeroRawKeys"] is True
    assert missions["guardrails"]["zeroCaptchaBypass"] is True
    assert missions["guardrails"]["zeroFactFabrication"] is True
    assert [h["id"] for h in missions["helpers"]] == [
        "pre-mapper-scout",
        "stuck-filing-investigator",
        "receipt-auditor",
    ]


def test_hostinger_box_kit_cgroup_caps_staggered_crons_and_skills_write_approval():
    compose = yaml.safe_load((KIT_DIR / "docker-compose.yml").read_text(encoding="utf-8"))
    services = compose["services"]
    for name in ("main-agent", "helper-1", "helper-2"):
        svc = services[name]
        assert svc["pids_limit"] == 256
        assert "1800m" in str(svc["mem_limit"])
        assert "1.5" in str(svc["cpus"])
    offsets = [str(services[name]["environment"]["HLT_CRON_OFFSET_MIN"]) for name in ("main-agent", "helper-1", "helper-2")]
    assert len(set(offsets)) == 3

    render_config = _load_module("render_config_kat1305", AGENT_DIR / "render_config.py")
    cfg = render_config.build_config({"HLT_AGENT_REF": "agent:victoria"})
    assert cfg["memory"]["write_approval"] is True
    assert cfg["skills"]["write_approval"] is True


def test_heartbeat_host_metrics_detect_memory_swap_cpu_steal_and_oom_kills():
    hb = _load_module("hostinger_heartbeat_metrics", KIT_DIR / "heartbeat.py")
    parsed = hb.parse_meminfo(
        "MemTotal:       8000000 kB\n"
        "MemAvailable:   1600000 kB\n"
        "SwapTotal:      2000000 kB\n"
        "SwapFree:       1000000 kB\n"
    )
    assert parsed == {"mem_used_pct": 80.0, "swap_used_pct": 50.0}
    assert hb.parse_cpu_steal_pct("cpu  100 0 100 700 0 0 0 100 0 0\n") == 10.0
    assert hb.count_oom_kills("normal\nOut of memory: Killed process 123 (python)\noom-kill:constraint\n") == 2

    healthy_health = {"reachable": True, "status": "ok", "mode": "missions_gateway"}
    assert hb.resolve_status(healthy_health, ["hlt-main-agent"], {"mem_used_pct": 72.0, "swap_used_pct": 5.0, "cpu_steal_pct": 2.0, "oom_kills": 0})[0] == "healthy"
    assert hb.resolve_status(healthy_health, ["hlt-main-agent"], {"mem_used_pct": 92.5, "swap_used_pct": 0.0, "cpu_steal_pct": 1.0, "oom_kills": 0}) == ("degraded", "host_memory_pressure:92.5%")
    assert hb.resolve_status(healthy_health, ["hlt-main-agent"], {"mem_used_pct": 65.0, "swap_used_pct": 40.0, "cpu_steal_pct": 1.0, "oom_kills": 0}) == ("degraded", "host_swap_thrash:40.0%")
    assert hb.resolve_status(healthy_health, ["hlt-main-agent"], {"mem_used_pct": 65.0, "swap_used_pct": 0.0, "cpu_steal_pct": 1.0, "oom_kills": 1}) == ("degraded", "host_oom_kills:1")
