"""Regression tests: provider:model settings are validated with ValueError."""

import pytest

from gpt_researcher.config.config import Config


def test_parse_llm_valid_values():
    assert Config.parse_llm("openai:gpt-4o-mini") == ("openai", "gpt-4o-mini")
    assert Config.parse_llm("ollama:granite3.3:2b") == (
        "ollama",
        "granite3.3:2b",
    )
    assert Config.parse_llm(" openai : gpt-4o-mini ") == (
        "openai",
        "gpt-4o-mini",
    )
    assert Config.parse_llm(None) == (None, None)


def test_parse_embedding_valid_values():
    assert Config.parse_embedding("openai:text-embedding-3-large") == (
        "openai",
        "text-embedding-3-large",
    )
    assert Config.parse_embedding(" openai : text-embedding-3-large ") == (
        "openai",
        "text-embedding-3-large",
    )
    assert Config.parse_embedding(None) == (None, None)


@pytest.mark.parametrize("parse", [Config.parse_llm, Config.parse_embedding])
def test_unsupported_provider_raises_value_error(parse):
    with pytest.raises(ValueError, match="Unsupported unknown-provider"):
        parse("unknown-provider:some-model")


@pytest.mark.parametrize("parse", [Config.parse_llm, Config.parse_embedding])
@pytest.mark.parametrize(
    "value",
    [":some-model", "openai:", "openai", "", "   ", 123, ["openai:model"]],
)
def test_malformed_values_raise_value_error(parse, value):
    with pytest.raises(ValueError):
        parse(value)


def _clean_env(monkeypatch):
    for name in (
        "CONFIG_PATH",
        "LLM_PROVIDER",
        "FAST_LLM_MODEL",
        "SMART_LLM_MODEL",
        "EMBEDDING_PROVIDER",
        "VISION_LLM",
    ):
        monkeypatch.delenv(name, raising=False)


def test_config_construction_trims_provider_and_model(monkeypatch):
    _clean_env(monkeypatch)
    monkeypatch.setenv("SMART_LLM", " openai : gpt-4o-mini ")
    monkeypatch.setenv("FAST_LLM", "ollama:granite3.3:2b")
    monkeypatch.setenv("EMBEDDING", " openai : text-embedding-3-large ")
    config = Config()
    assert (config.smart_llm_provider, config.smart_llm_model) == (
        "openai",
        "gpt-4o-mini",
    )
    assert (config.fast_llm_provider, config.fast_llm_model) == (
        "ollama",
        "granite3.3:2b",
    )
    assert (config.embedding_provider, config.embedding_model) == (
        "openai",
        "text-embedding-3-large",
    )


def test_config_construction_rejects_empty_model(monkeypatch):
    _clean_env(monkeypatch)
    monkeypatch.setenv("SMART_LLM", "openai:")
    with pytest.raises(ValueError, match="SMART_LLM"):
        Config()
