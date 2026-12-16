"""The server checks its configured LLMs with a live request at startup."""
import asyncio
import logging
import sys
import types
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))

from server import startup_checks  # noqa: E402
from server.startup_checks import StartupCheckError, run_startup_checks  # noqa: E402


class ProviderError(Exception):
    def __init__(self, status_code, message):
        super().__init__(message)
        self.status_code = status_code


def make_config(fast="gpt-4o-mini", smart="gpt-4o", strategic="gpt-4o", provider="azure_openai"):
    return types.SimpleNamespace(
        fast_llm_provider=provider, fast_llm_model=fast, fast_token_limit=6000,
        smart_llm_provider=provider, smart_llm_model=smart, smart_token_limit=12000,
        strategic_llm_provider=provider, strategic_llm_model=strategic, strategic_token_limit=8000,
        temperature=0.4,
        llm_kwargs={},
    )


@pytest.fixture
def providers(monkeypatch):
    """Patch get_llm; ``responses[model]`` is what that model's request returns or raises."""
    responses = {}
    calls = []

    def fake_get_llm(provider_name, **kwargs):
        calls.append((provider_name, kwargs))
        async def get_chat_response(*args, **_):
            return await _respond(kwargs["model"])

        provider = MagicMock()
        provider.get_chat_response = AsyncMock(side_effect=get_chat_response)
        return provider

    async def _respond(model):
        result = responses.get(model, "OK")
        if isinstance(result, BaseException):
            raise result
        if callable(result):
            return await result()
        return result

    monkeypatch.setattr(startup_checks, "get_llm", fake_get_llm)
    monkeypatch.setenv("STARTUP_LLM_CHECK", "fail")
    monkeypatch.delenv("STARTUP_LLM_CHECK_TIMEOUT", raising=False)
    monkeypatch.delenv("LLM_KWARGS", raising=False)
    return types.SimpleNamespace(responses=responses, calls=calls)


def test_settings_that_share_a_model_are_checked_once_with_the_largest_limit():
    checks = startup_checks.configured_llms(make_config())

    assert [(c.model, c.settings, c.max_tokens) for c in checks] == [
        ("gpt-4o-mini", ["FAST_LLM"], 6000),
        ("gpt-4o", ["SMART_LLM", "STRATEGIC_LLM"], 12000),
    ]


async def test_passes_when_every_model_answers(providers):
    providers.responses["gpt-4o-mini"] = ""  # an empty reply still means the request was accepted

    checks = await run_startup_checks(make_config())

    assert [c.error for c in checks] == [None, None]
    assert len(providers.calls) == 2


async def test_fail_mode_stops_with_the_failing_settings_and_the_reason(providers):
    providers.responses["missing-deployment"] = ProviderError(
        404, "Error code: 404 - DeploymentNotFound"
    )

    with pytest.raises(StartupCheckError) as error:
        await run_startup_checks(make_config(smart="missing-deployment"))

    message = str(error.value)
    assert "SMART_LLM (azure_openai:missing-deployment): Error code: 404 - DeploymentNotFound" in message
    assert "STARTUP_LLM_CHECK=warn" in message
    # Models that answered are not reported.
    assert "gpt-4o-mini" not in message


async def test_warn_mode_logs_and_starts_anyway(providers, monkeypatch, caplog):
    monkeypatch.setenv("STARTUP_LLM_CHECK", "warn")
    providers.responses["gpt-4o"] = ProviderError(401, "Error code: 401 - invalid key")

    with caplog.at_level(logging.WARNING, logger=startup_checks.logger.name):
        checks = await run_startup_checks(make_config())

    assert [c.error for c in checks] == [None, "Error code: 401 - invalid key"]
    assert "SMART_LLM, STRATEGIC_LLM (azure_openai:gpt-4o): Error code: 401 - invalid key" in caplog.text


async def test_off_mode_sends_nothing(providers, monkeypatch):
    monkeypatch.setenv("STARTUP_LLM_CHECK", "off")

    assert await run_startup_checks(make_config()) == []
    assert providers.calls == []


async def test_missing_credentials_are_reported(providers, monkeypatch):
    def no_credentials(provider_name, **kwargs):
        raise ValueError("Missing credentials. Please pass an `api_key`")

    monkeypatch.setattr(startup_checks, "get_llm", no_credentials)

    with pytest.raises(StartupCheckError, match="Missing credentials"):
        await run_startup_checks(make_config())


async def test_a_model_that_does_not_answer_in_time_fails(providers, monkeypatch):
    monkeypatch.setenv("STARTUP_LLM_CHECK_TIMEOUT", "0.05")

    async def hang():
        await asyncio.sleep(5)

    providers.responses["gpt-4o"] = hang

    with pytest.raises(StartupCheckError, match="no response within 0.05s"):
        await run_startup_checks(make_config())


async def test_the_request_matches_a_real_run(providers, monkeypatch):
    # LLM_KWARGS overrides the configured temperature, exactly as in create_chat_completion.
    monkeypatch.setenv("LLM_KWARGS", '{"temperature": 1}')

    await run_startup_checks(make_config(fast="gpt-4o", smart="gpt-4o", strategic="gpt-4o"))

    [(provider_name, kwargs)] = providers.calls
    assert provider_name == "azure_openai"
    assert kwargs["model"] == "gpt-4o"
    assert kwargs["temperature"] == 1
    assert kwargs["max_tokens"] == 12000


@pytest.mark.parametrize(
    "variable, value",
    [("STARTUP_LLM_CHECK", "sometimes"), ("STARTUP_LLM_CHECK_TIMEOUT", "soon"), ("STARTUP_LLM_CHECK_TIMEOUT", "0")],
)
async def test_invalid_settings_are_rejected(providers, monkeypatch, variable, value):
    monkeypatch.setenv(variable, value)

    with pytest.raises(StartupCheckError, match=variable):
        await run_startup_checks(make_config())


async def test_server_does_not_start_when_the_check_fails(monkeypatch, tmp_path):
    from backend.server import app as app_module

    monkeypatch.chdir(tmp_path)  # the lifespan creates ./outputs
    monkeypatch.setattr(
        app_module, "run_startup_checks", AsyncMock(side_effect=StartupCheckError("bad settings"))
    )

    with pytest.raises(SystemExit):
        async with app_module.lifespan(app_module.app):
            pass


async def test_server_starts_when_the_check_passes(monkeypatch, tmp_path):
    from backend.server import app as app_module

    monkeypatch.chdir(tmp_path)
    check = AsyncMock(return_value=[])
    monkeypatch.setattr(app_module, "run_startup_checks", check)

    async with app_module.lifespan(app_module.app):
        pass
    check.assert_awaited_once()
