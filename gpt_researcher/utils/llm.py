"""LLM utilities for GPT Researcher.

This module provides utility functions for interacting with various
LLM providers through a unified interface.
"""
from __future__ import annotations

import logging
import os
from collections.abc import Callable
from typing import Any
import asyncio

from langchain_core.output_parsers import PydanticOutputParser
from langchain_core.prompts import PromptTemplate

from gpt_researcher.llm_provider.generic.base import (
    SUPPORT_REASONING_EFFORT_MODELS,
    ReasoningEfforts,
    _message_text,
    supports_temperature,
)
from gpt_researcher.llm_provider.minimax import MINIMAX_MODEL_SPECS

from ..prompts import PromptFamily
from .costs import calculate_llm_cost
from .validators import Subtopics


def get_llm(llm_provider: str, **kwargs):
    """Get an LLM provider instance.

    Args:
        llm_provider: The name of the LLM provider (e.g., 'openai', 'anthropic').
        **kwargs: Additional keyword arguments passed to the provider.

    Returns:
        A GenericLLMProvider instance configured for the specified provider.
    """
    from gpt_researcher.llm_provider import GenericLLMProvider
    return GenericLLMProvider.from_provider(llm_provider, **kwargs)


# Vision models bill an image by its dimensions, usually around this many tokens.
_IMAGE_TOKEN_ESTIMATE = 1000


def _cost_input(messages: list[dict[str, Any]]) -> str:
    """Render messages for the fallback cost estimate.

    An inline image is megabytes of base64. Counting that as text is slow and
    reports dollars for a call that costs a fraction of a cent :-)
    """
    def without_image_data(message):
        content = message.get("content") if isinstance(message, dict) else None
        if not isinstance(content, list):
            return message
        return {**message, "content": [
            " image" * _IMAGE_TOKEN_ESTIMATE
            if isinstance(part, dict) and part.get("type") == "image_url" else part
            for part in content
        ]}

    return str([without_image_data(message) for message in messages])


async def create_chat_completion(
        messages: list[dict[str, str]],
        model: str | None = None,
        temperature: float | None = 0.4,
        max_tokens: int | None = 4000,
        llm_provider: str | None = None,
        stream: bool = False,
        websocket: Any | None = None,
        llm_kwargs: dict[str, Any] | None = None,
        cost_callback: callable = None,
        reasoning_effort: str | None = ReasoningEfforts.Medium.value,
        research_budget_exceeded: Callable[[], bool] | None = None,
        max_attempts: int = 10,
        **kwargs
) -> str:
    """Create a chat completion using the OpenAI API
    Args:
        messages (list[dict[str, str]]): The messages to send to the chat completion.
        model (str, optional): The model to use. Defaults to None.
        temperature (float, optional): The temperature to use. Defaults to 0.4.
        max_tokens (int, optional): The max tokens to use. Defaults to 4000.
        llm_provider (str, optional): The LLM Provider to use.
        stream (bool): Whether to stream the response. Defaults to False.
        websocket (WebSocket): The websocket used in the current request,
        llm_kwargs (dict[str, Any], optional): Additional LLM keyword arguments. Defaults to None.
        cost_callback: Callback function for updating cost.
        research_budget_exceeded: Stop research calls and retries when the run
            budget is spent. Final report writing omits this callback.
        reasoning_effort (str, optional): Reasoning effort for OpenAI's reasoning models. Defaults to 'low'.
        max_attempts (int): Attempts before giving up. Streams to a websocket are never retried.
        **kwargs: Additional keyword arguments.
    Returns:
        str: The response from the chat completion.
    """
    # validate input
    if model is None:
        raise ValueError("Model cannot be None")
    # Sanity guard against absurd values (e.g., env var typos). The actual
    # per-model output limits are enforced by the upstream provider.
    max_output_tokens = 200_000
    if llm_provider in ("minimax", "minimax_anthropic"):
        # MiniMax models document higher limits than the guard for everyone else. :-)
        max_output_tokens = MINIMAX_MODEL_SPECS.get(model, {}).get("max_output_tokens", max_output_tokens)
    if max_tokens is not None and max_tokens > max_output_tokens:
        raise ValueError(
            f"max_tokens={max_tokens} exceeds the {max_output_tokens} output "
            f"token limit accepted for {model}. "
            "Check your FAST_TOKEN_LIMIT / SMART_TOKEN_LIMIT / "
            "STRATEGIC_TOKEN_LIMIT env vars for typos."
        )

    # Get the provider from supported providers
    provider_kwargs = {'model': model}

    if model in SUPPORT_REASONING_EFFORT_MODELS:
        provider_kwargs['reasoning_effort'] = reasoning_effort

    if supports_temperature(model):
        provider_kwargs['temperature'] = temperature
    else:
        # These models enforce their default temperature, but output limits
        # still apply (langchain-openai maps max_tokens to the API's
        # max_completion_tokens). Note that for reasoning models the limit
        # covers reasoning tokens too, so budgets need extra headroom.
        provider_kwargs['temperature'] = None
    provider_kwargs['max_tokens'] = max_tokens

    # Caller/env overrides win over the computed defaults above. Applied last on purpose: before this the
    # unconditional ``provider_kwargs['temperature'] = ...`` clobbered a temperature passed through
    # ``llm_kwargs`` or ``LLM_KWARGS`` — the documented escape hatch — so providers that accept exactly one
    # temperature (Moonshot kimi-k3 answers 400 "only 1 is allowed for this model" to 0.35) could not be used.
    if llm_kwargs:
        provider_kwargs.update(llm_kwargs)
    elif os.environ.get("LLM_KWARGS"):
        import json
        try:
            provider_kwargs.update(json.loads(os.environ["LLM_KWARGS"]))
        except json.JSONDecodeError:
            pass

    if llm_provider == "openai":
        base_url = os.environ.get("OPENAI_BASE_URL", None)
        if base_url:
            provider_kwargs['openai_api_base'] = base_url

    provider = get_llm(llm_provider, **provider_kwargs)
    response = ""
    # create response
    if stream and websocket is not None:
        max_attempts = 1
    last_exception: Exception | None = None
    for attempt in range(1, max_attempts + 1):
        if research_budget_exceeded and research_budget_exceeded():
            return ""
        try:
            response = await provider.get_chat_response(
                messages, stream, websocket, **kwargs
            )
        except Exception as exc:
            last_exception = exc
            logging.getLogger(__name__).warning(
                f"LLM request failed (attempt {attempt}/{max_attempts}): {exc}"
            )
            if attempt < max_attempts:
                await asyncio.sleep(min(2 ** (attempt - 1), 8))
                continue
            break

        # A provider can bill a completed request that returns empty content
        # after spending its budget on reasoning, so account for every call.
        if cost_callback:
            llm_costs = calculate_llm_cost(
                llm_provider=llm_provider,
                model=model,
                input_content=_cost_input(messages),
                output_content=response,
                response_metadata=provider.last_response_metadata,
                usage_metadata=provider.last_usage_metadata,
                request_options=provider_kwargs,
            )
            cost_callback(llm_costs)

        if not response:
            if research_budget_exceeded and research_budget_exceeded():
                return ""
            last_exception = RuntimeError("Empty response from LLM provider")
            logging.getLogger(__name__).warning(
                f"LLM returned empty response (attempt {attempt}/{max_attempts})"
            )
            if attempt < max_attempts:
                await asyncio.sleep(min(2 ** (attempt - 1), 8))
                continue
            break

        return response

    logging.error(f"Failed to get response from {llm_provider} API")
    raise RuntimeError(f"Failed to get response from {llm_provider} API") from last_exception


async def construct_subtopics(
    task: str,
    data: str,
    config,
    subtopics: list = [],
    prompt_family: type[PromptFamily] | PromptFamily = PromptFamily,
    cost_callback: callable = None,
    **kwargs
) -> list:
    """
    Construct subtopics based on the given task and data.

    Args:
        task (str): The main task or topic.
        data (str): Additional data for context.
        config: Configuration settings.
        subtopics (list, optional): Existing subtopics. Defaults to [].
        prompt_family (PromptFamily): Family of prompts
        cost_callback: Callback function for updating cost.
        **kwargs: Additional keyword arguments.

    Returns:
        list: A list of constructed subtopics.
    """
    try:
        parser = PydanticOutputParser(pydantic_object=Subtopics)

        prompt = PromptTemplate(
            template=prompt_family.generate_subtopics_prompt(),
            input_variables=["task", "data", "subtopics", "max_subtopics"],
            partial_variables={
                "format_instructions": parser.get_format_instructions()},
        )

        provider_kwargs = {'model': config.smart_llm_model}

        if config.smart_llm_model in SUPPORT_REASONING_EFFORT_MODELS:
            provider_kwargs['reasoning_effort'] = ReasoningEfforts.High.value
        elif supports_temperature(config.smart_llm_model):
            provider_kwargs['temperature'] = config.temperature
        else:
            # None, not the configured value. These models reject a temperature,
            # and leaving the key out lets some clients fill in their own default.
            provider_kwargs['temperature'] = None
        provider_kwargs['max_tokens'] = config.smart_token_limit

        if config.llm_kwargs:
            provider_kwargs.update(config.llm_kwargs)

        provider = get_llm(config.smart_llm_provider, **provider_kwargs)

        model = provider.llm

        inputs = {
            "task": task,
            "data": data,
            "subtopics": subtopics,
            "max_subtopics": config.max_subtopics
        }
        response = await (prompt | model).ainvoke(inputs, **kwargs)

        # The call is billed even when its output can't be parsed below.
        if cost_callback:
            cost_callback(calculate_llm_cost(
                llm_provider=config.smart_llm_provider,
                model=config.smart_llm_model,
                input_content=prompt.format(**inputs),
                output_content=response if isinstance(response, str) else _message_text(response),
                response_metadata=getattr(response, "response_metadata", None),
                usage_metadata=getattr(response, "usage_metadata", None),
                request_options=provider_kwargs,
            ))

        output = await parser.ainvoke(response)

        return output

    except Exception as e:
        logging.getLogger(__name__).error(
            "Exception in parsing subtopics: %s", e, exc_info=True
        )
        return subtopics
