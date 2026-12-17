"""Grader (judge) model shared by the evals.

The judge is configured separately from the researcher, so changing SMART_LLM
does not change how reports are graded. Set EVAL_GRADER_MODEL to override the
pinned default.
"""

import os

from langchain_openai import ChatOpenAI

from gpt_researcher.llm_provider.generic.base import supports_temperature

DEFAULT_GRADER_MODEL = "gpt-5.6-sol"


def get_grader_model_name() -> str:
    return os.getenv("EVAL_GRADER_MODEL") or DEFAULT_GRADER_MODEL


def build_grader_model(**kwargs) -> ChatOpenAI:
    model = get_grader_model_name()
    if supports_temperature(model):
        kwargs["temperature"] = 0
    return ChatOpenAI(
        model_name=model, openai_api_key=os.getenv("OPENAI_API_KEY"), **kwargs
    )
