"""Regression coverage for citations extracted from MCP tool results."""

import pytest

from gpt_researcher.mcp.research import MCPResearchSkill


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
