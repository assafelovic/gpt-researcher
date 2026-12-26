"""MiniMax endpoints and model metadata."""

from __future__ import annotations

import os
from typing import Literal


MINIMAX_ENDPOINTS = {
    "global_en": {
        "openai": "https://api.minimax.io/v1",
        "anthropic": "https://api.minimax.io/anthropic",
    },
    "cn_zh": {
        "openai": "https://api.minimaxi.com/v1",
        "anthropic": "https://api.minimaxi.com/anthropic",
    },
}

MINIMAX_DEFAULT_MODEL = "MiniMax-M3.1-Flash"

# Recommended models only; explicit legacy and custom model IDs remain valid.
MINIMAX_MODEL_SPECS = {
    MINIMAX_DEFAULT_MODEL: {
        "context_window": 1_000_000,
        "max_output_tokens": 524_288,
        "thinking": ("adaptive",),
        "reasoning_effort": ("low", "medium", "high", "xhigh", "max"),
        "pricing_usd_per_million_tokens": {
            "input": 0.15,
            "output": 0.60,
            "cache_read": 0.015,
            "cache_write": None,
        },
    },
    "MiniMax-M4": {
        "context_window": 1_000_000,
        "max_output_tokens": 262_144,
        "input_modalities": ("text", "image", "video"),
        "thinking": ("adaptive",),
        "reasoning_effort": ("low", "medium", "high", "xhigh", "max"),
        "pricing_usd_per_million_tokens": {
            "input": 0.80,
            "output": 3.10,
            "cache_read": 0.05,
            "cache_write": None,
        },
    },
    "MiniMax-M3": {
        "context_window": 1_000_000,
        "input_modalities": ("text", "image", "video"),
        "thinking": ("adaptive", "disabled"),
        "pricing_usd_per_million_tokens": {
            "input": 0.3,
            "output": 1.2,
            "cache_read": 0.06,
            "cache_write": None,
        },
        "pricing_above_512k_usd_per_million_tokens": {
            "input": 0.6,
            "output": 2.4,
            "cache_read": 0.12,
            "cache_write": None,
        },
    },
}


def get_minimax_base_url(protocol: Literal["openai", "anthropic"]) -> str:
    """Resolve a regional MiniMax endpoint for the requested protocol."""
    env_name = (
        "MINIMAX_BASE_URL"
        if protocol == "openai"
        else "MINIMAX_ANTHROPIC_BASE_URL"
    )
    region = os.getenv("MINIMAX_REGION", "global_en")
    base_url = os.getenv(env_name) or MINIMAX_ENDPOINTS.get(region, {}).get(protocol)
    if not base_url:
        supported_regions = ", ".join(sorted(MINIMAX_ENDPOINTS))
        raise ValueError(
            f"Unsupported MINIMAX_REGION={region!r}; choose one of {supported_regions}"
        )

    base_url = base_url.rstrip("/")
    required_suffix = "/v1" if protocol == "openai" else "/anthropic"
    if not base_url.endswith(required_suffix):
        raise ValueError(
            f"{env_name} must end with {required_suffix}; received {base_url!r}"
        )
    return base_url
