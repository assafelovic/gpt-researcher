"""Regression coverage for citations extracted from MCP tool results."""

from types import SimpleNamespace

import pytest

from gpt_researcher.mcp.research import MCPResearchSkill


@pytest.mark.parametrize(
    "failure",
    [
        {"isError": True, "content": [{"type": "text", "text": "Quota exceeded"}]},
        {"is_error": True, "structured_content": {"results": [{"title": "Partial"}]}},
        SimpleNamespace(isError=True, content=[]),
        SimpleNamespace(status="error", content="Lookup failed"),
    ],
)
def test_tool_errors_are_not_research_sources(failure):
    skill = MCPResearchSkill(cfg=None)

    assert skill._process_tool_result("search", failure) == []


def test_successful_result_can_discuss_errors():
    skill = MCPResearchSkill(cfg=None)
    result = {"isError": False, "content": [{"type": "text", "text": "Error rates fell"}]}

    assert skill._process_tool_result("search", result)[0]["body"] == "Error rates fell"


@pytest.mark.parametrize("url_key", ["url", "href"])
def test_single_source_keeps_the_same_citation_as_a_list(url_key):
    skill = MCPResearchSkill(cfg=None)
    source = {
        "title": "Field report",
        url_key: "https://example.org/report",
        "content": "Observed results",
    }

    assert skill._process_tool_result("search", source) == [
        {"title": source["title"], "href": source[url_key], "body": source["content"]}
    ]
    assert skill._process_tool_result("search", source) == skill._process_tool_result(
        "search", [source]
    )


@pytest.mark.parametrize("key", ["structuredContent", "structured_content"])
def test_structured_sources_take_priority_over_text_fallback(key):
    skill = MCPResearchSkill(cfg=None)
    result = {
        "content": [{"type": "text", "text": "Summary only"}],
        key: {
            "results": [
                {"title": "First", "url": "https://example.org/1", "content": "A"},
                {"title": "Second", "href": "https://example.org/2", "body": "B"},
            ]
        },
    }

    assert skill._process_tool_result("search", result) == [
        {"title": "First", "href": "https://example.org/1", "body": "A"},
        {"title": "Second", "href": "https://example.org/2", "body": "B"},
    ]


def test_text_blocks_without_a_source_still_use_the_tool_uri():
    skill = MCPResearchSkill(cfg=None)
    result = {"content": [{"type": "text", "text": "Summary only"}]}

    assert skill._process_tool_result("search", result) == [
        {"title": "Result from search", "href": "mcp://search", "body": "Summary only"}
    ]
