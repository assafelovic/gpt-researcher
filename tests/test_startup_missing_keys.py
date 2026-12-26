"""The startup message names missing API keys, offline and without values. :-)"""
import logging
import socket

import pytest
from fastapi.testclient import TestClient

from backend.server import app as app_module
from backend.server import startup_checks
from gpt_researcher.llm_provider.generic import base


@pytest.fixture(autouse=True)
def clean_settings(monkeypatch):
    names = {name for keys in (startup_checks.LLM_KEYS, startup_checks.RETRIEVER_KEYS)
             for group in keys.values() for name in group}
    for name in names | {"RETRIEVER", "LLM_KWARGS", "CONFIG_PATH", "LLM_PROVIDER",
                         "FAST_LLM", "SMART_LLM", "STRATEGIC_LLM"}:
        monkeypatch.delenv(name, raising=False)


def messages(caplog):
    with caplog.at_level(logging.WARNING, logger=startup_checks.logger.name):
        startup_checks.warn_about_missing_api_keys()
    return [record.getMessage() for record in caplog.records if record.name == startup_checks.logger.name]


def test_names_each_missing_key_and_the_settings_that_use_it(caplog):
    [message] = messages(caplog)
    assert "OPENAI_API_KEY (used by FAST_LLM, SMART_LLM, STRATEGIC_LLM)" in message
    assert "TAVILY_API_KEY (used by RETRIEVER)" in message


def test_never_prints_a_key_that_is_set(caplog, monkeypatch):
    monkeypatch.setenv("OPENAI_API_KEY", "secret-value")
    [message] = messages(caplog)
    assert "OPENAI_API_KEY" not in message
    assert "secret-value" not in message


@pytest.mark.parametrize("settings", [
    {"OPENAI_API_KEY": "x", "TAVILY_API_KEY": "x"},
    {"FAST_LLM": "ollama:a", "SMART_LLM": "ollama:a", "STRATEGIC_LLM": "ollama:a", "RETRIEVER": "duckduckgo,arxiv"},
    {"LLM_KWARGS": '{"api_key": "x"}', "RETRIEVER": "duckduckgo"},
    {"FAST_LLM": "google_genai:a", "SMART_LLM": "google_genai:a", "STRATEGIC_LLM": "google_genai:a",
     "GEMINI_API_KEY": "x", "RETRIEVER": "duckduckgo"},
])
def test_is_silent_when_nothing_is_missing(caplog, monkeypatch, settings):
    for name, value in settings.items():
        monkeypatch.setenv(name, value)
    assert messages(caplog) == []


def test_a_broken_setting_does_not_stop_the_server_or_leak_its_value(caplog, monkeypatch):
    monkeypatch.setenv("LLM_KWARGS", "secret-value")
    monkeypatch.setenv("SMART_LLM", "not-a-provider:secret-value")
    [message] = messages(caplog)
    assert message.startswith("Could not check the API keys")
    assert "secret-value" not in message


def test_startup_makes_no_provider_or_network_call(caplog, monkeypatch):
    def forbidden(*args, **kwargs):
        raise AssertionError("startup must stay offline")

    monkeypatch.setattr(base.GenericLLMProvider, "from_provider", forbidden)
    monkeypatch.setattr(socket, "create_connection", forbidden)
    monkeypatch.setattr(socket, "getaddrinfo", forbidden)
    with caplog.at_level(logging.WARNING), TestClient(app_module.app) as client:
        assert client.get("/").status_code == 200
    assert "Missing API keys: OPENAI_API_KEY" in caplog.text
