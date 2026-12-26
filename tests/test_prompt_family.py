"""Prompt-family selection must preserve the caller's configuration."""

import json

import pytest

import gpt_researcher.agent as agent_module
from gpt_researcher.config.config import Config
from gpt_researcher.config.variables.default import DEFAULT_CONFIG
from langchain_core.documents import Document

from gpt_researcher.prompts import (
    Granite3PromptFamily,
    Granite33PromptFamily,
    GranitePromptFamily,
    PromptFamily,
    get_prompt_family,
    prompt_family_mapping,
)
from gpt_researcher.utils.enum import PromptFamily as PromptFamilyEnum


@pytest.fixture(autouse=True)
def clear_config_environment(monkeypatch):
    for key in DEFAULT_CONFIG:
        monkeypatch.delenv(key, raising=False)
    monkeypatch.delenv("CONFIG_PATH", raising=False)
    monkeypatch.delenv("EMBEDDING_PROVIDER", raising=False)


@pytest.mark.parametrize("name", ["unknown-family", ""])
def test_invalid_prompt_family_warns_and_returns_default_with_config(name):
    config = Config()

    with pytest.warns(UserWarning, match="Using default prompt family: default prompt"):
        family = get_prompt_family(name, config)

    assert type(family) is PromptFamily
    assert family.cfg is config


@pytest.mark.parametrize("name", list(PromptFamilyEnum))
@pytest.mark.parametrize("use_string", [False, True], ids=["enum", "string"])
def test_valid_prompt_family_preserves_config(name, use_string):
    config = Config()

    family = get_prompt_family(name.value if use_string else name, config)

    assert type(family) is prompt_family_mapping[name.value]
    assert family.cfg is config


@pytest.mark.parametrize("source", ["argument", "environment", "file"])
def test_researcher_initializes_with_invalid_prompt_family(monkeypatch, tmp_path, source):
    # Retriever setup is outside the prompt-family selection under test.
    monkeypatch.setattr(agent_module, "get_retrievers", lambda *_args: [])
    kwargs = {}
    if source == "argument":
        kwargs["prompt_family"] = "unknown-family"
    elif source == "environment":
        monkeypatch.setenv("PROMPT_FAMILY", "unknown-family")
    else:
        config_path = tmp_path / "config.json"
        config_path.write_text(json.dumps({"PROMPT_FAMILY": "unknown-family"}))
        kwargs["config_path"] = str(config_path)

    with pytest.warns(UserWarning, match="Using default prompt family: default prompt"):
        researcher = agent_module.GPTResearcher(query="Test question", verbose=False, **kwargs)

    assert type(researcher.prompt_family) is PromptFamily
    assert researcher.prompt_family.cfg is researcher.cfg


@pytest.mark.parametrize("metadata", [{}, {"title": "Settings"}])
def test_granite33_preserves_first_line_indentation(metadata):
    source = "    primary:\n    replicas: 2"
    rendered = Granite33PromptFamily.pretty_print_docs(
        [Document(page_content=source, metadata=metadata)]
    )
    assert source in rendered


@pytest.mark.parametrize(
    ("model", "expected"),
    [
        # Parameter sizes containing "3" are not the Granite version.
        ("ibm-granite/granite-4.0-h-350m", PromptFamily),
        ("ibm-granite/granite-4.0-h-1b", PromptFamily),
        ("ibm/granite-13b-chat-v2", PromptFamily),
        ("ibm/granite-13b-instruct-v2", PromptFamily),
        ("ibm-granite/granite-3b-code-instruct", PromptFamily),
        # Genuine Granite 3.x identifiers keep their formatting.
        ("ibm-granite/granite-3.0-8b-instruct", Granite3PromptFamily),
        ("ibm-granite/granite-3.1-8b-instruct", Granite3PromptFamily),
        ("ibm-granite/granite-3.2-8b-instruct", Granite3PromptFamily),
        ("ibm-granite/granite-3.3-8b-instruct", Granite33PromptFamily),
        ("granite3.3:8b", Granite33PromptFamily),
        ("granite3-dense:8b", Granite3PromptFamily),
        ("granite-3-8b-instruct", Granite3PromptFamily),
    ],
)
def test_granite_version_comes_from_version_token_not_parameter_size(model, expected):
    config = Config()
    config.smart_llm = model

    assert GranitePromptFamily(config)._get_granite_class() is expected


@pytest.mark.parametrize(
    ("metadata", "expected_title"),
    [
        ({"source": "https://example.test/a"}, ""),
        ({"source": "https://example.test/a", "title": None}, ""),
        ({"source": "https://example.test/a", "title": ""}, ""),
        ({"source": "https://example.test/a", "title": "Real Title"}, "Real Title"),
        # A literal "None" string is caller-supplied data, not a missing title.
        ({"source": "https://example.test/a", "title": "None"}, "None"),
        ({"source": "https://example.test/a", "title": 0}, "0"),
    ],
)
@pytest.mark.parametrize("family", [PromptFamily, Granite3PromptFamily])
def test_pretty_print_docs_never_renders_missing_title_as_none(
    family, metadata, expected_title
):
    rendered = family.pretty_print_docs(
        [Document(page_content="body", metadata=metadata)]
    )
    assert f"Title: {expected_title}\n" in rendered
    assert "https://example.test/a" in rendered
    assert "body" in rendered
