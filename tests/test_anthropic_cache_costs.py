"""Anthropic prompt-cache token pricing (issue #1986)."""
from __future__ import annotations

import importlib.util
from pathlib import Path

import pytest


def _load_costs():
    path = Path(__file__).resolve().parents[1] / "gpt_researcher" / "utils" / "costs.py"
    spec = importlib.util.spec_from_file_location("gptr_costs_under_test", path)
    mod = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(mod)
    return mod


def test_anthropic_cache_creation_tokens_increase_cost():
    costs = _load_costs()
    base = costs.calculate_llm_cost(
        llm_provider="anthropic",
        model="claude-sonnet-4-5",
        input_content="",
        output_content="",
        response_metadata={
            "model": "claude-sonnet-4-5",
            "usage": {"input_tokens": 50, "output_tokens": 300},
        },
    )
    with_cache = costs.calculate_llm_cost(
        llm_provider="anthropic",
        model="claude-sonnet-4-5",
        input_content="",
        output_content="",
        response_metadata={
            "model": "claude-sonnet-4-5",
            "usage": {
                "input_tokens": 50,
                "cache_creation_input_tokens": 4000,
                "cache_read_input_tokens": 0,
                "output_tokens": 300,
            },
        },
    )
    assert base == 0.00465
    assert abs(with_cache - 0.01965) < 1e-12
    assert with_cache > base


def test_anthropic_cache_read_tokens_increase_cost():
    costs = _load_costs()
    with_read = costs.calculate_llm_cost(
        llm_provider="anthropic",
        model="claude-sonnet-4-5",
        input_content="",
        output_content="",
        response_metadata={
            "model": "claude-sonnet-4-5",
            "usage": {
                "input_tokens": 50,
                "cache_creation_input_tokens": 0,
                "cache_read_input_tokens": 4000,
                "output_tokens": 300,
            },
        },
    )
    assert abs(with_read - 0.00585) < 1e-12


@pytest.mark.parametrize(
    ("details", "total_input", "expected"),
    [
        ({"cache_read": 4000}, 4050, 0.00585),
        ({"cache_creation": 4000}, 4050, 0.01965),
        ({"cache_read": 2000, "cache_creation": 1000}, 3050, 0.009),
        (
            {
                "cache_read": 2000,
                "cache_creation": 0,
                "ephemeral_5m_input_tokens": 1000,
                "ephemeral_1h_input_tokens": 0,
            },
            3050,
            0.009,
        ),
        ({"cache_read": 4000}, 50, 0.00465),
        ({"cache_read": -1}, 50, 0.00465),
    ],
)
def test_anthropic_stream_cache_cost(details, total_input, expected):
    costs = _load_costs()
    cost = costs.calculate_llm_cost(
        llm_provider="anthropic",
        model="claude-sonnet-4-5",
        input_content="",
        output_content="",
        usage_metadata={
            "input_tokens": total_input,
            "output_tokens": 300,
            "input_token_details": details,
        },
    )
    assert cost == pytest.approx(expected)


@pytest.mark.parametrize("five_min, one_hour", [(0, 1000), (600, 400)])
def test_anthropic_cache_write_lifetimes(five_min, one_hour):
    costs = _load_costs()
    model = "claude-sonnet-4-5"
    writes = {
        "ephemeral_5m_input_tokens": five_min,
        "ephemeral_1h_input_tokens": one_hour,
    }
    native = {
        "input_tokens": 50,
        "output_tokens": 300,
        "cache_read_input_tokens": 2000,
        "cache_creation_input_tokens": 1000,
        "cache_creation": writes,
    }
    streamed = {
        "input_tokens": 3050,
        "output_tokens": 300,
        "input_token_details": {"cache_read": 2000, **writes},
    }
    expected = (50 * 3 + 300 * 15 + 2000 * 0.30 + five_min * 3.75 + one_hour * 6) / 1_000_000

    assert costs.calculate_anthropic_cost(
        model, response_metadata={"usage": native}
    ) == pytest.approx(expected)
    assert costs.calculate_anthropic_cost(
        model, usage_metadata=streamed
    ) == pytest.approx(expected)


def test_anthropic_flat_cache_counts_are_already_separate():
    costs = _load_costs()
    usage = {"input_tokens": 50, "output_tokens": 300, "cache_read_input_tokens": 4000}
    cost = costs.calculate_anthropic_cost("claude-sonnet-4-5", usage_metadata=usage)
    assert cost == pytest.approx(0.00585)
