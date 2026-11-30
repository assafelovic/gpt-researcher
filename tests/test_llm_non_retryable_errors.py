"""Errors the provider will return again on every attempt fail immediately.

Before this, a bad key (401), an unknown deployment (404) or a rejected
parameter (400) went through all 10 attempts with backoff, so a misconfigured
run sat for about a minute before reporting an error.
"""
from unittest.mock import AsyncMock, MagicMock, patch

import httpx
import pytest

from gpt_researcher.utils.llm import create_chat_completion, is_retryable_error


class ProviderError(Exception):
    """Shaped like openai/anthropic SDK errors: a ``status_code`` attribute."""

    def __init__(self, status_code, message="provider error"):
        super().__init__(message)
        self.status_code = status_code


async def _complete(provider):
    with (
        patch("gpt_researcher.utils.llm.get_llm", return_value=provider),
        patch("gpt_researcher.utils.llm.asyncio.sleep", new_callable=AsyncMock) as sleep,
    ):
        try:
            return await create_chat_completion(
                messages=[{"role": "user", "content": "hi"}],
                model="gpt-4o",
                llm_provider="azure_openai",
            ), sleep
        except RuntimeError as error:
            return error, sleep


@pytest.mark.parametrize("status", [400, 401, 403, 404, 422])
async def test_request_errors_are_not_retried(status):
    provider = MagicMock()
    provider.get_chat_response = AsyncMock(
        side_effect=ProviderError(status, f"Error code: {status} - rejected")
    )

    error, sleep = await _complete(provider)

    assert isinstance(error, RuntimeError)
    assert provider.get_chat_response.await_count == 1
    sleep.assert_not_awaited()
    # The cause is part of the message, so the UI can show why it failed.
    assert f"Error code: {status} - rejected" in str(error)


@pytest.mark.parametrize("status", [408, 429, 500, 503])
async def test_transient_errors_are_still_retried(status):
    provider = MagicMock()
    provider.get_chat_response = AsyncMock(
        side_effect=[ProviderError(status), "research result"]
    )

    result, sleep = await _complete(provider)

    assert result == "research result"
    assert provider.get_chat_response.await_count == 2
    sleep.assert_awaited_once()


async def test_errors_without_a_status_are_still_retried():
    provider = MagicMock()
    provider.get_chat_response = AsyncMock(
        side_effect=[ConnectionError("reset by peer"), "research result"]
    )

    result, _ = await _complete(provider)

    assert result == "research result"


def test_status_is_found_on_httpx_responses_and_wrapped_errors():
    request = httpx.Request("POST", "https://example.invalid")
    http_error = httpx.HTTPStatusError(
        "unauthorized", request=request, response=httpx.Response(401, request=request)
    )
    assert not is_retryable_error(http_error)

    wrapped = RuntimeError("wrapper")
    wrapped.__cause__ = ProviderError(404)
    assert not is_retryable_error(wrapped)

    assert is_retryable_error(ProviderError(429))
    assert is_retryable_error(ValueError("no status"))
