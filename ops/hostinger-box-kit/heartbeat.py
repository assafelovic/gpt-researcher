#!/usr/bin/env python3
"""Zero-dependency 30-minute Hostinger box heartbeat for Katailyst /fleet#hosts.

Reads local container health (default http://127.0.0.1:8080/health) and reports
live status to Katailyst's MCP endpoint via `system.heartbeat({ code, status })`.
Never prints tokens or raw secrets.
"""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import urllib.error
import urllib.request
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

DEFAULT_ENV_FILE = Path("/etc/hlt/heartbeat.env")
DEFAULT_MCP_URL = "https://katailyst.com/api/mcp"
DEFAULT_HEALTH_URL = "http://127.0.0.1:8080/health"
MEM_DEGRADED_PCT = 90.0
SWAP_DEGRADED_PCT = 35.0
CPU_STEAL_DEGRADED_PCT = 25.0


def parse_meminfo(raw: str) -> dict[str, float | None]:
    """Parse Linux /proc/meminfo into memory and swap usage percentages."""
    kb: dict[str, int] = {}
    for line in raw.splitlines():
        if ":" not in line:
            continue
        key, _, rest = line.partition(":")
        parts = rest.strip().split()
        if parts and parts[0].isdigit():
            kb[key.strip()] = int(parts[0])
    mem_total = kb.get("MemTotal", 0)
    mem_avail = kb.get("MemAvailable", kb.get("MemFree", 0))
    swap_total = kb.get("SwapTotal", 0)
    swap_free = kb.get("SwapFree", 0)
    mem_used_pct = (
        round(((mem_total - mem_avail) / mem_total) * 100.0, 1)
        if mem_total > 0
        else None
    )
    swap_used_pct = (
        round(((swap_total - swap_free) / swap_total) * 100.0, 1)
        if swap_total > 0
        else 0.0
    )
    return {"mem_used_pct": mem_used_pct, "swap_used_pct": swap_used_pct}


def parse_cpu_steal_pct(raw: str) -> float | None:
    """Compute cumulative CPU steal share from the first aggregate `cpu ` line in /proc/stat."""
    for line in raw.splitlines():
        if line.startswith("cpu "):
            parts = line.split()[1:]
            if len(parts) >= 8 and all(p.isdigit() for p in parts[:8]):
                nums = [int(p) for p in parts]
                total = sum(nums)
                steal = nums[7]
                return round((steal / total) * 100.0, 2) if total > 0 else 0.0
            break
    return None


def count_oom_kills(dmesg_output: str) -> int:
    """Count kernel OOM killer events present in dmesg output."""
    count = 0
    for line in dmesg_output.splitlines():
        lowered = line.lower()
        if "out of memory: killed process" in lowered or "oom-kill" in lowered:
            count += 1
    return count


def collect_host_metrics(
    *,
    meminfo_path: Path = Path("/proc/meminfo"),
    stat_path: Path = Path("/proc/stat"),
) -> dict[str, Any]:
    """Read Linux host RAM, swap, CPU steal, and OOM-kill counts (fail-soft off Linux)."""
    metrics: dict[str, Any] = {
        "mem_used_pct": None,
        "swap_used_pct": None,
        "cpu_steal_pct": None,
        "oom_kills": 0,
    }
    try:
        if meminfo_path.is_file():
            metrics.update(parse_meminfo(meminfo_path.read_text(encoding="utf-8", errors="ignore")))
    except OSError:
        pass
    try:
        if stat_path.is_file():
            metrics["cpu_steal_pct"] = parse_cpu_steal_pct(stat_path.read_text(encoding="utf-8", errors="ignore"))
    except OSError:
        pass
    try:
        out = subprocess.check_output(
            ["dmesg", "--ctime"],
            stderr=subprocess.DEVNULL,
            text=True,
            timeout=5,
        )
        metrics["oom_kills"] = count_oom_kills(out)
    except Exception:
        metrics["oom_kills"] = 0
    return metrics


def load_env_file(path: Path = DEFAULT_ENV_FILE) -> dict[str, str]:
    values: dict[str, str] = {}
    if not path.is_file():
        return values
    for raw in path.read_text(encoding="utf-8", errors="ignore").splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, val = line.partition("=")
        key = key.strip()
        val = val.strip().strip('"').strip("'")
        if key:
            values[key] = val
    return values


def probe_local_health(url: str = DEFAULT_HEALTH_URL, timeout: float = 5.0) -> dict[str, Any]:
    if not url:
        return {"reachable": False, "status": "unconfigured"}
    try:
        req = urllib.request.Request(url, method="GET")
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            body = json.loads(resp.read().decode("utf-8", errors="replace"))
            return {
                "reachable": resp.status == 200,
                "http_status": resp.status,
                "status": body.get("status", "unknown"),
                "mode": body.get("mode", "unknown"),
                "agent": body.get("agent"),
                "agent_ref": body.get("agent_ref"),
            }
    except Exception as exc:
        return {"reachable": False, "status": "unreachable", "error": type(exc).__name__}


def running_containers() -> list[str]:
    try:
        out = subprocess.check_output(
            ["docker", "ps", "--format", "{{.Names}}"],
            stderr=subprocess.DEVNULL,
            text=True,
            timeout=5,
        )
        return [line.strip() for line in out.splitlines() if line.strip()]
    except Exception:
        return []


def resolve_status(
    health: dict[str, Any],
    containers: list[str],
    metrics: dict[str, Any] | None = None,
) -> tuple[str, str]:
    if metrics:
        oom_kills = int(metrics.get("oom_kills") or 0)
        mem_pct = metrics.get("mem_used_pct")
        swap_pct = metrics.get("swap_used_pct")
        steal_pct = metrics.get("cpu_steal_pct")
        if oom_kills > 0:
            return "degraded", f"host_oom_kills:{oom_kills}"
        if isinstance(mem_pct, (int, float)) and mem_pct >= MEM_DEGRADED_PCT:
            return "degraded", f"host_memory_pressure:{mem_pct}%"
        if isinstance(swap_pct, (int, float)) and swap_pct >= SWAP_DEGRADED_PCT:
            return "degraded", f"host_swap_thrash:{swap_pct}%"
        if isinstance(steal_pct, (int, float)) and steal_pct >= CPU_STEAL_DEGRADED_PCT:
            return "degraded", f"host_cpu_steal:{steal_pct}%"
    if health.get("reachable") and health.get("status") in {"ok", "healthy"}:
        return "healthy", str(health.get("mode") or "health_ok")
    if not health.get("reachable") and any("hermes" in name.lower() for name in containers):
        return "healthy", "docker_hermes_running"
    return "degraded", str(health.get("error") or health.get("status") or "unhealthy")


def build_heartbeat_payload(
    *,
    system_code: str,
    health: dict[str, Any],
    containers: list[str],
    metrics: dict[str, Any] | None = None,
) -> dict[str, Any]:
    status, _reason = resolve_status(health, containers, metrics)
    return {
        "jsonrpc": "2.0",
        "id": 1,
        "method": "tools/call",
        "params": {
            "name": "system.heartbeat",
            "arguments": {
                "code": system_code,
                "status": status,
            },
        },
    }


def _mcp_body_has_error(body: str) -> str | None:
    """Detect JSON-RPC or MCP tool errors across JSON and SSE responses."""
    text = body.strip()
    if not text:
        return "empty_response"
    candidates: list[str] = []
    if text.startswith("{"):
        candidates.append(text)
    else:
        for line in text.splitlines():
            if line.startswith("data:"):
                candidates.append(line[5:].strip())
    for raw in candidates:
        try:
            parsed = json.loads(raw)
        except json.JSONDecodeError:
            continue
        if isinstance(parsed, dict):
            if parsed.get("error"):
                return "jsonrpc_error"
            result = parsed.get("result")
            if isinstance(result, dict) and result.get("isError") is True:
                return "mcp_tool_error"
            return None
    if '"isError":true' in text or '"isError": true' in text:
        return "mcp_tool_error"
    if '"error":' in text:
        return "jsonrpc_error"
    return None


def send_heartbeat(
    *,
    mcp_url: str,
    token: str,
    payload: dict[str, Any],
    timeout: float = 20.0,
) -> tuple[bool, int, str]:
    req = urllib.request.Request(
        mcp_url,
        data=json.dumps(payload).encode("utf-8"),
        headers={
            "Authorization": f"Bearer {token}",
            "Content-Type": "application/json",
            "Accept": "application/json, text/event-stream",
        },
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            body = resp.read().decode("utf-8", errors="ignore")
            if resp.status < 200 or resp.status >= 300:
                return False, resp.status, f"http_{resp.status}"
            err = _mcp_body_has_error(body)
            if err:
                return False, resp.status, err
            return True, resp.status, "recorded"
    except urllib.error.HTTPError as exc:
        return False, exc.code, f"http_{exc.code}"
    except Exception as exc:
        return False, 0, type(exc).__name__


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--dry-run", action="store_true")
    cli_args = parser.parse_args()

    env = {**load_env_file(), **os.environ}
    code = (env.get("HLT_SYSTEM_CODE") or env.get("HLT_SYSTEM_SLUG") or "").strip()
    token = (env.get("KATAILYST_HEARTBEAT_TOKEN") or env.get("KATAILYST2_MCP_TOKEN") or "").strip()
    if not code:
        print(json.dumps({"error": "missing_system_code"}))
        return 1

    mcp_url = (env.get("KATAILYST_MCP_URL") or DEFAULT_MCP_URL).strip()
    health_url = (env.get("HLT_HEALTH_URL") or DEFAULT_HEALTH_URL).strip()
    health = probe_local_health(health_url)
    containers = running_containers()
    metrics = collect_host_metrics()
    status, reason = resolve_status(health, containers, metrics)
    payload = build_heartbeat_payload(
        system_code=code, health=health, containers=containers, metrics=metrics
    )

    out: dict[str, Any] = {
        "code": code,
        "checked_at": datetime.now(timezone.utc).isoformat(),
        "status": status,
        "check": reason,
        "containers": len(containers),
        "metrics": metrics,
        "mode": "dry_run" if cli_args.dry_run else "send",
    }
    if cli_args.dry_run:
        print(json.dumps(out))
        return 0 if status == "healthy" else 1
    if not token:
        out["error"] = "missing_token"
        print(json.dumps(out))
        return 1

    ok, http_code, result = send_heartbeat(mcp_url=mcp_url, token=token, payload=payload)
    out["http"] = http_code
    out["heartbeat"] = result
    print(json.dumps(out))
    return 0 if (ok and status == "healthy") else 1


if __name__ == "__main__":
    raise SystemExit(main())
