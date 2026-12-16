"""Check the configured LLMs with a live request when the server starts.

A wrong key, endpoint, deployment name or unsupported parameter otherwise only
shows up when the first user starts a research run. This sends one short
request to each configured model at startup, built exactly like the requests a
run sends (same temperature, token limit and ``LLM_KWARGS`` overrides), and
stops the server with a clear message if any of them fails.

Settings (environment variables):
    STARTUP_LLM_CHECK          fail (default): stop the server if a model fails
                               warn: log the failures and start anyway
                               off: skip the check
    STARTUP_LLM_CHECK_TIMEOUT  seconds to wait for each model (default 60)
"""
from __future__ import annotations

import asyncio
import logging
import os
from dataclasses import dataclass, field

from gpt_researcher.config.config import Config
from gpt_researcher.llm_provider.generic.base import ReasoningEfforts
from gpt_researcher.utils.llm import build_provider_kwargs, get_llm

from .server_utils import describe_error

logger = logging.getLogger(__name__)

MODE_ENV = "STARTUP_LLM_CHECK"
TIMEOUT_ENV = "STARTUP_LLM_CHECK_TIMEOUT"
MODES = ("fail", "warn", "off")
DEFAULT_MODE = "fail"
DEFAULT_TIMEOUT_SECONDS = 60.0
CHECK_PROMPT = [{"role": "user", "content": "Reply with the single word: OK"}]
LLM_SETTINGS = ("fast", "smart", "strategic")


class StartupCheckError(RuntimeError):
    """Raised when a configured model fails the startup check."""


@dataclass
class LLMCheck:
    """One provider/model pair and the settings that use it."""

    provider: str
    model: str
    max_tokens: int | None
    settings: list[str] = field(default_factory=list)
    error: str | None = None

    @property
    def label(self) -> str:
        return f"{', '.join(self.settings)} ({self.provider}:{self.model})"


def check_mode() -> str:
    mode = os.environ.get(MODE_ENV, DEFAULT_MODE).strip().lower()
    if mode not in MODES:
        raise StartupCheckError(
            f"{MODE_ENV}={mode!r} is not valid. Use one of: {', '.join(MODES)}."
        )
    return mode


def check_timeout() -> float:
    raw = os.environ.get(TIMEOUT_ENV)
    if raw is None:
        return DEFAULT_TIMEOUT_SECONDS
    try:
        timeout = float(raw)
    except ValueError:
        timeout = 0
    if timeout <= 0:
        raise StartupCheckError(f"{TIMEOUT_ENV}={raw!r} must be a positive number of seconds.")
    return timeout


def configured_llms(cfg: Config) -> list[LLMCheck]:
    """The distinct models in FAST_LLM, SMART_LLM and STRATEGIC_LLM.

    Settings that share a model are checked once, with the largest of their
    token limits, so a limit the model rejects is caught too.
    """
    checks: dict[tuple[str, str], LLMCheck] = {}
    for setting in LLM_SETTINGS:
        provider = getattr(cfg, f"{setting}_llm_provider")
        model = getattr(cfg, f"{setting}_llm_model")
        max_tokens = getattr(cfg, f"{setting}_token_limit", None)
        check = checks.setdefault((provider, model), LLMCheck(provider, model, max_tokens))
        check.settings.append(f"{setting.upper()}_LLM")
        if max_tokens is not None and (check.max_tokens is None or max_tokens > check.max_tokens):
            check.max_tokens = max_tokens
    return list(checks.values())


async def check_llm(check: LLMCheck, cfg: Config, timeout: float) -> LLMCheck:
    """Send one request; record the error on ``check`` if it fails.

    An empty reply still counts as a pass: the provider accepted the request,
    and reasoning models can spend a short reply entirely on reasoning.
    """
    try:
        kwargs = build_provider_kwargs(
            model=check.model,
            llm_provider=check.provider,
            temperature=cfg.temperature,
            max_tokens=check.max_tokens,
            llm_kwargs=cfg.llm_kwargs,
            # Low effort keeps the check fast; the parameter is still sent.
            reasoning_effort=ReasoningEfforts.Low.value,
        )
        provider = get_llm(check.provider, **kwargs)
        await asyncio.wait_for(
            provider.get_chat_response(CHECK_PROMPT, stream=False), timeout
        )
    except asyncio.TimeoutError:
        check.error = f"no response within {timeout:g}s (set {TIMEOUT_ENV} to wait longer)"
    except Exception as error:  # report every failure, never crash the check itself
        check.error = describe_error(error)
    return check


def failure_message(failed: list[LLMCheck], mode: str) -> str:
    lines = ["Startup check failed: these models could not be reached."]
    lines += [f"  - {check.label}: {check.error}" for check in failed]
    if mode == "fail":
        lines.append(
            f"Fix the settings in your .env (keys, endpoint, model or deployment names), "
            f"or set {MODE_ENV}=warn to start anyway."
        )
    return "\n".join(lines)


async def run_startup_checks(cfg: Config | None = None) -> list[LLMCheck]:
    """Check every configured model. Raises StartupCheckError in ``fail`` mode."""
    mode = check_mode()
    if mode == "off":
        logger.info(f"Startup LLM check skipped ({MODE_ENV}=off).")
        return []

    timeout = check_timeout()
    cfg = cfg or Config()
    checks = configured_llms(cfg)
    logger.info(
        "Startup LLM check: sending one request to "
        + ", ".join(check.label for check in checks)
    )
    await asyncio.gather(*(check_llm(check, cfg, timeout) for check in checks))

    failed = [check for check in checks if check.error]
    if not failed:
        logger.info("Startup LLM check passed.")
        return checks

    message = failure_message(failed, mode)
    if mode == "fail":
        raise StartupCheckError(message)
    logger.warning(message)
    return checks
