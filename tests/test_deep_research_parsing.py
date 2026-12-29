import json
from types import SimpleNamespace

import pytest

import gpt_researcher.skills.deep_research as deep_research_module
from gpt_researcher.skills.deep_research import (
    DeepResearchSkill,
    MAX_CONTEXT_WORDS,
    parse_follow_up_questions_response,
    parse_research_results_response,
    parse_search_queries_response,
    trim_context_to_word_limit,
)


def make_skill() -> DeepResearchSkill:
    cfg = SimpleNamespace(
        strategic_llm_provider="anthropic",
        strategic_llm_model="claude-haiku-4-5",
        reasoning_effort="medium",
        deep_research_breadth=3,
        deep_research_depth=2,
        deep_research_concurrency=2,
        config_path=None,
        # Config.__init__ always sets this; the double has to match or the
        # skill's llm_kwargs pass-through raises AttributeError here only.
        llm_kwargs={},
    )
    researcher = SimpleNamespace(
        cfg=cfg,
        websocket=None,
        tone=None,
        headers={},
        visited_urls=set(),
        query_domains=[],
        retrievers=[SimpleNamespace()],
        research_sources=[],
        mcp_configs=None,
        mcp_strategy=None,
        report_source="web",
        document_urls=None,
        documents=None,
        vector_store=None,
        vector_store_filter=None,
    )
    return DeepResearchSkill(researcher)


@pytest.mark.asyncio
async def test_query_domains_reach_planning_and_child_researchers(monkeypatch):
    from unittest.mock import AsyncMock, Mock

    skill = make_skill()
    domains = ["example.org"]
    skill.researcher.query_domains = domains
    search = AsyncMock(return_value=[])
    monkeypatch.setattr(deep_research_module, "get_search_results", search)
    monkeypatch.setattr(deep_research_module, "create_chat_completion", AsyncMock(return_value="[]"))
    await skill.generate_research_plan("topic")

    child = Mock()
    child.conduct_research = AsyncMock(return_value="context")
    child.visited_urls = set()
    child.research_sources = []
    factory = Mock(return_value=child)
    monkeypatch.setattr("gpt_researcher.GPTResearcher", factory)
    skill.researcher.add_costs = Mock()
    monkeypatch.setattr(skill, "generate_search_queries", AsyncMock(return_value=[
        {"query": "follow-up", "researchGoal": "goal"},
    ]))
    monkeypatch.setattr(skill, "process_research_results", AsyncMock(return_value={
        "learnings": [], "citations": {}, "followUpQuestions": [],
    }))
    await skill.deep_research("topic", breadth=1, depth=1)

    assert search.await_args.kwargs["query_domains"] == domains
    assert factory.call_args.kwargs["query_domains"] == domains


@pytest.mark.asyncio
@pytest.mark.parametrize(("source", "expected"), [
    ("web", "web"), ("local", "local"), ("hybrid", "hybrid"), ("azure", "azure"),
    ("langchain_documents", "langchain_documents"), ("langchain_vectorstore", "langchain_vectorstore"),
    ("static", "web"),  # children get no source_urls, so "static" would leave them without a source
])
async def test_report_source_reaches_child_researchers(monkeypatch, source, expected):
    from unittest.mock import AsyncMock, Mock

    skill = make_skill()
    store = object()
    parent = skill.researcher
    parent.report_source = source
    parent.document_urls = ["https://example.org/a.pdf"]
    parent.documents = [object()]
    parent.vector_store = SimpleNamespace(vector_store=store)
    parent.vector_store_filter = {"team": "a"}
    parent.add_costs = Mock()
    child = Mock(research_sources=[], visited_urls=set())
    child.conduct_research = AsyncMock(return_value="")
    factory = Mock(return_value=child)
    monkeypatch.setattr("gpt_researcher.GPTResearcher", factory)
    monkeypatch.setattr(skill, "generate_search_queries", AsyncMock(return_value=[
        {"query": "follow-up", "researchGoal": "goal"},
    ]))

    await skill.deep_research("topic", breadth=1, depth=1)

    kwargs = factory.call_args.kwargs
    assert kwargs["report_source"] == expected
    assert kwargs["document_urls"] == parent.document_urls
    assert kwargs["documents"] == parent.documents
    assert kwargs["vector_store"] is (store if source == "langchain_vectorstore" else None)
    assert kwargs["vector_store_filter"] == {"team": "a"}


def stub_search_results(monkeypatch):
    async def fake_get_search_results(*args, **kwargs):
        return []

    monkeypatch.setattr(deep_research_module, "get_search_results", fake_get_search_results)


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("response", "expected"),
    [
        (
            '[{"query":"q1","researchGoal":"g1"},{"query":"q2","researchGoal":"g2"}]',
            [
                {"query": "q1", "researchGoal": "g1"},
                {"query": "q2", "researchGoal": "g2"},
            ],
        ),
        (
            'Sure — here is the JSON.\n```json\n[{"query":"q1","researchGoal":"g1"}]\n```',
            [{"query": "q1", "researchGoal": "g1"}],
        ),
        (
            "1. Query: q1\n   Goal: g1\n2. Query: q2\n   Goal: g2",
            [
                {"query": "q1", "researchGoal": "g1"},
                {"query": "q2", "researchGoal": "g2"},
            ],
        ),
        (
            "- Query: q1\n- Goal: g1\n- Query: q2\n- Goal: g2",
            [
                {"query": "q1", "researchGoal": "g1"},
                {"query": "q2", "researchGoal": "g2"},
            ],
        ),
        (
            "Query: q1\nGoal: g1\nQuery: q2\nGoal: g2",
            [
                {"query": "q1", "researchGoal": "g1"},
                {"query": "q2", "researchGoal": "g2"},
            ],
        ),
    ],
)
async def test_generate_search_queries_parses_supported_formats(monkeypatch, response, expected):
    skill = make_skill()

    async def fake_create_chat_completion(**kwargs):
        return response

    monkeypatch.setattr(deep_research_module, "create_chat_completion", fake_create_chat_completion)

    assert await skill.generate_search_queries("topic", num_queries=3) == expected


@pytest.mark.asyncio
async def test_generate_search_queries_prompt_requires_json(monkeypatch):
    skill = make_skill()
    captured = {}

    async def fake_create_chat_completion(**kwargs):
        captured["messages"] = kwargs["messages"]
        return "[]"

    monkeypatch.setattr(deep_research_module, "create_chat_completion", fake_create_chat_completion)

    await skill.generate_search_queries("topic", num_queries=2)

    system_prompt = captured["messages"][0]["content"]
    user_prompt = captured["messages"][1]["content"]
    assert "Return valid JSON only" in system_prompt
    assert "Return ONLY a JSON array of objects" in user_prompt


@pytest.mark.parametrize(
    "response",
    [
        '[{"query":" alpha ","researchGoal":"first"},'
        '{"query":"alpha","researchGoal":"duplicate"},'
        '{"query":"beta","researchGoal":"second"}]',
        "Query: alpha\nGoal: first\nQuery: alpha\nGoal: duplicate\nQuery: beta\nGoal: second",
    ],
)
def test_duplicate_search_queries_do_not_consume_breadth(response):
    assert parse_search_queries_response(response, 2) == [
        {"query": "alpha", "researchGoal": "first"},
        {"query": "beta", "researchGoal": "second"},
    ]


def test_parse_search_queries_response_repairs_trailing_comma():
    response = '[{"query": "test query", "researchGoal": "test goal",}]'

    result = parse_search_queries_response(response, num_queries=3)

    assert result
    assert result[0]["query"] == "test query"
    assert result[0]["researchGoal"] == "test goal"


def test_parse_search_queries_response_accepts_uppercase_json_fence():
    response = '```JSON\n[{"query": "x", "researchGoal": "y"}]\n```'

    result = parse_search_queries_response(response, num_queries=3)

    assert result
    assert result[0]["query"] == "x"


@pytest.mark.parametrize(
    "blank_item",
    [
        {"query": "   ", "researchGoal": "goal"},
        {"query": "query", "researchGoal": " \t "},
        {"query": "", "researchGoal": "goal"},
        {"query": "query", "researchGoal": None},
    ],
)
def test_parse_search_queries_response_rejects_blank_required_fields(blank_item):
    response = json.dumps([blank_item, {"query": " kept ", "researchGoal": " goal "}])

    result = parse_search_queries_response(response, num_queries=3)

    assert result == [{"query": "kept", "researchGoal": "goal"}]


def test_parse_search_queries_response_returns_empty_when_all_fields_blank():
    response = json.dumps([{"query": "   ", "researchGoal": "goal"}])

    assert parse_search_queries_response(response, num_queries=3) == []


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("response", "expected"),
    [
        ('{"questions":["What changed in 2025?","What should we compare?"]}', ["What changed in 2025?", "What should we compare?"]),
        ('Intro\n```json\n{"questions":["What changed in 2025?"]}\n```', ["What changed in 2025?"]),
        ("1. Question: What changed in 2025?\n2. Question: What should we compare?", ["What changed in 2025?", "What should we compare?"]),
        ("- What changed in 2025?\n- What should we compare?", ["What changed in 2025?", "What should we compare?"]),
    ],
)
async def test_generate_research_plan_parses_supported_formats(monkeypatch, response, expected):
    skill = make_skill()
    stub_search_results(monkeypatch)

    async def fake_create_chat_completion(**kwargs):
        return response

    monkeypatch.setattr(deep_research_module, "create_chat_completion", fake_create_chat_completion)

    assert await skill.generate_research_plan("topic", num_questions=3) == expected


@pytest.mark.asyncio
async def test_generate_research_plan_prompt_requires_json(monkeypatch):
    skill = make_skill()
    captured = {}
    stub_search_results(monkeypatch)

    async def fake_create_chat_completion(**kwargs):
        captured["messages"] = kwargs["messages"]
        return '{"questions":[]}'

    monkeypatch.setattr(deep_research_module, "create_chat_completion", fake_create_chat_completion)

    await skill.generate_research_plan("topic", num_questions=2)

    system_prompt = captured["messages"][0]["content"]
    user_prompt = captured["messages"][1]["content"]
    assert "Return valid JSON only" in system_prompt
    assert '{"questions": ["<question 1>", "<question 2>"]}' in user_prompt


@pytest.mark.asyncio
async def test_single_branch_breadth_is_preserved_at_the_next_depth(monkeypatch):
    from unittest.mock import AsyncMock, Mock

    import gpt_researcher

    skill = make_skill()
    skill.researcher.add_costs = Mock()
    child = Mock(research_sources=[], visited_urls=set())
    child.conduct_research = AsyncMock(return_value="context")
    monkeypatch.setattr(gpt_researcher, "GPTResearcher", Mock(return_value=child))

    async def generate_queries(_query, num_queries):
        return [
            {"query": f"query-{i}", "researchGoal": "goal"}
            for i in range(num_queries)
        ]

    monkeypatch.setattr(skill, "generate_search_queries", generate_queries)
    monkeypatch.setattr(
        skill, "process_research_results",
        AsyncMock(return_value={"learnings": [], "citations": {}, "followUpQuestions": []}),
    )

    await skill.deep_research("topic", breadth=1, depth=2)

    assert child.conduct_research.await_count == 2


def test_parse_follow_up_questions_response_repairs_missing_quote():
    response = '{"questions": ["What is X", "Why is Y?]}'

    result = parse_follow_up_questions_response(response, num_questions=3)

    assert result
    assert result[0] == "What is X"


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("response", "expected"),
    [
        (
            '{"learnings":[{"insight":"Insight 1","sourceUrl":"https://a.test"},{"insight":"Insight 2","sourceUrl":""}],"followUpQuestions":["What next?","Why now?"]}',
            {
                "learnings": ["Insight 1", "Insight 2"],
                "followUpQuestions": ["What next?", "Why now?"],
                "citations": {"Insight 1": "https://a.test"},
            },
        ),
        (
            'Here is the JSON:\n```json\n{"learnings":[{"insight":"Insight 1","sourceUrl":"https://a.test"}],"followUpQuestions":["What next?"]}\n```',
            {
                "learnings": ["Insight 1"],
                "followUpQuestions": ["What next?"],
                "citations": {"Insight 1": "https://a.test"},
            },
        ),
        (
            "1. Learning [https://a.test]: Insight 1\n2. Learning [https://b.test]: Insight 2\n3. Question: What next?",
            {
                "learnings": ["Insight 1", "Insight 2"],
                "followUpQuestions": ["What next?"],
                "citations": {
                    "Insight 1": "https://a.test",
                    "Insight 2": "https://b.test",
                },
            },
        ),
        (
            "- Learning [https://a.test]: Insight 1\n- Learning: Insight 2 https://b.test\n- What next?",
            {
                "learnings": ["Insight 1", "Insight 2"],
                "followUpQuestions": ["What next?"],
                "citations": {
                    "Insight 1": "https://a.test",
                    "Insight 2": "https://b.test",
                },
            },
        ),
        (
            "Learning [https://a.test]: Insight 1\nQuestion: What next?",
            {
                "learnings": ["Insight 1"],
                "followUpQuestions": ["What next?"],
                "citations": {"Insight 1": "https://a.test"},
            },
        ),
    ],
)
async def test_process_research_results_parses_supported_formats(monkeypatch, response, expected):
    skill = make_skill()

    async def fake_create_chat_completion(**kwargs):
        return response

    monkeypatch.setattr(deep_research_module, "create_chat_completion", fake_create_chat_completion)

    assert await skill.process_research_results("topic", "context", num_learnings=3) == expected


@pytest.mark.asyncio
async def test_process_research_results_prompt_requires_json(monkeypatch):
    skill = make_skill()
    captured = {}

    async def fake_create_chat_completion(**kwargs):
        captured["messages"] = kwargs["messages"]
        return '{"learnings":[],"followUpQuestions":[]}'

    monkeypatch.setattr(deep_research_module, "create_chat_completion", fake_create_chat_completion)

    await skill.process_research_results("topic", "context", num_learnings=2)

    system_prompt = captured["messages"][0]["content"]
    user_prompt = captured["messages"][1]["content"]
    assert "Return valid JSON only" in system_prompt
    assert '"learnings": [{"insight": "<insight>", "sourceUrl": "<url or empty string>"}]' in user_prompt


# json_repair collects every bracketed fragment of a response into one list, so a
# citation such as "[1]" next to the answer hides the answer inside that list.
@pytest.mark.parametrize(
    "template",
    [
        "Based on sources [1] and [2]:\n{answer}",
        "Based on source [1]:\n```json\n{answer}\n```",
        "{answer}\nThese build on source [1].",
    ],
)
def test_json_answer_survives_brackets_in_surrounding_text(template):
    queries = [{"query": "q1", "researchGoal": "g1"}, {"query": "q2", "researchGoal": "g2"}]
    questions = ["What changed?", "What is next?"]
    results = {
        "learnings": [{"insight": "Costs fell", "sourceUrl": "https://example.org/a"}],
        "followUpQuestions": ["Why?"],
    }

    def reply(answer):
        return template.replace("{answer}", json.dumps(answer))

    assert parse_search_queries_response(reply(queries), 3) == queries
    assert parse_follow_up_questions_response(reply({"questions": questions}), 3) == questions
    assert parse_research_results_response(reply(results), 3) == {
        "learnings": ["Costs fell"],
        "followUpQuestions": ["Why?"],
        "citations": {"Costs fell": "https://example.org/a"},
    }


def test_parse_responses_return_empty_values_for_blank_input():
    expected_research_results = {
        "learnings": [],
        "followUpQuestions": [],
        "citations": {},
    }

    for response in ("", "   \n  \t  "):
        assert parse_search_queries_response(response, num_queries=3) == []
        assert parse_follow_up_questions_response(response, num_questions=3) == []
        assert parse_research_results_response(response, num_learnings=3) == expected_research_results


@pytest.mark.asyncio
async def test_deep_research_keeps_learnings_in_discovery_order(monkeypatch):
    from unittest.mock import AsyncMock, Mock

    import gpt_researcher

    skill = make_skill()
    skill.researcher.add_costs = Mock()
    child = Mock(research_sources=[], visited_urls=set())
    child.conduct_research = AsyncMock(return_value="context")
    monkeypatch.setattr(gpt_researcher, "GPTResearcher", Mock(return_value=child))
    monkeypatch.setattr(
        skill, "generate_search_queries",
        AsyncMock(return_value=[{"query": "follow-up", "researchGoal": "goal"}]),
    )
    discovered = ["third", "first", "second", "fourth"]
    monkeypatch.setattr(
        skill, "process_research_results",
        AsyncMock(return_value={
            "learnings": [*discovered, "first"],
            "citations": {},
            "followUpQuestions": [],
        }),
    )

    result = await skill.deep_research("topic", breadth=1, depth=1)

    assert result["learnings"] == discovered


@pytest.mark.parametrize(
    "response",
    [
        json.dumps({
            "learnings": [
                {"insight": "First", "sourceUrl": "https://first.test"},
                {"insight": "First", "sourceUrl": "https://duplicate.test"},
                {"insight": "Extra", "sourceUrl": "https://extra.test"},
            ],
            "followUpQuestions": ["What next?"],
        }),
        "Learning [https://first.test]: First\n"
        "Learning [https://duplicate.test]: First\n"
        "Learning [https://extra.test]: Extra\n"
        "Question: What next?",
    ],
)
def test_truncated_learnings_cannot_add_or_overwrite_citations(response):
    result = parse_research_results_response(response, num_learnings=1)

    assert result == {
        "learnings": ["First"],
        "followUpQuestions": ["What next?"],
        "citations": {"First": "https://first.test"},
    }


def test_parse_research_results_response_preserves_full_json_url():
    response = (
        '{"learnings": [{"insight": "fact",'
        ' "sourceUrl": "https://example.com/path?x=1&y=2"}],'
        ' "followUpQuestions": []}'
    )

    result = parse_research_results_response(response, num_learnings=3)

    assert result["citations"]["fact"] == "https://example.com/path?x=1&y=2"


def test_parse_research_results_response_extracts_inline_legacy_url():
    response = "Learning: stuff happened at https://example.com/api/v1?key=value"

    result = parse_research_results_response(response, num_learnings=3)

    assert result["learnings"] == ["stuff happened at"]
    assert result["citations"]["stuff happened at"] == "https://example.com/api/v1?key=value"


@pytest.mark.asyncio
async def test_run_preserves_shared_visited_set(monkeypatch):
    from unittest.mock import AsyncMock

    skill = make_skill()
    parent = skill.researcher
    parent.query = "topic"
    parent.get_costs = lambda: 0
    parent.log_handler = None
    shared = parent.visited_urls
    shared.add("https://example.org/seed")
    monkeypatch.setattr(skill, "generate_research_plan", AsyncMock(return_value=[]))
    monkeypatch.setattr(skill, "deep_research", AsyncMock(return_value={
        "learnings": [], "citations": {}, "visited_urls": ["https://example.org/new"],
    }))

    await skill.run()

    assert parent.visited_urls is shared
    assert shared == {"https://example.org/seed", "https://example.org/new"}


def test_trim_context_to_word_limit_keeps_first_item_when_it_alone_exceeds_cap():
    oversized_item = "word " * (MAX_CONTEXT_WORDS + 500)

    result = trim_context_to_word_limit([oversized_item], max_words=MAX_CONTEXT_WORDS)

    assert result, "trim_context_to_word_limit() should not return an empty context when the first item is oversized"
    assert len(result[0].split()) == MAX_CONTEXT_WORDS


def test_trim_context_to_word_limit_preserves_recent_context_and_keeps_one_oversized_tail_item():
    earlier = "early context " * 50
    oversized_latest = "latest " * (MAX_CONTEXT_WORDS + 250)

    result = trim_context_to_word_limit([earlier, oversized_latest], max_words=MAX_CONTEXT_WORDS)

    assert result == [" ".join(oversized_latest.split()[:MAX_CONTEXT_WORDS])]


@pytest.mark.parametrize("field", ["followUpQuestions", "questions"])
@pytest.mark.parametrize("payload", ["What next?", {"question": "What next?"}, 42])
@pytest.mark.asyncio
async def test_process_results_keeps_learnings_with_invalid_question_container(
    monkeypatch, field, payload
):
    skill = make_skill()
    response = json.dumps({
        "learnings": [{"insight": "Verified fact", "sourceUrl": "https://example.test/fact"}],
        field: payload,
    })

    async def fake_create_chat_completion(**kwargs):
        return response

    monkeypatch.setattr(deep_research_module, "create_chat_completion", fake_create_chat_completion)
    result = await skill.process_research_results("topic", "source context")

    assert result == {
        "learnings": ["Verified fact"],
        "citations": {"Verified fact": "https://example.test/fact"},
        "followUpQuestions": [],
    }


def test_research_results_only_use_nonempty_string_questions():
    response = json.dumps({
        "learnings": ["Verified fact"],
        "followUpQuestions": [None, 42, {"question": "not a string"}, "  What next?  ", "  "],
    })
    result = parse_research_results_response(response, num_learnings=1)
    assert result["followUpQuestions"] == ["What next?"]
    assert result["learnings"] == ["Verified fact"]


def test_research_plan_only_uses_nonempty_string_questions():
    response = json.dumps({
        "questions": [None, 42, {"question": "not a string"}, "  What next?  ", "  "],
    })
    assert parse_follow_up_questions_response(response, num_questions=1) == ["What next?"]


@pytest.mark.asyncio
async def test_zero_concurrency_is_rejected_before_branches_wait(monkeypatch):
    import asyncio
    from unittest.mock import AsyncMock

    researcher = make_skill().researcher
    researcher.cfg.deep_research_concurrency = 0

    with pytest.raises(ValueError, match="DEEP_RESEARCH_CONCURRENCY must be at least 1"):
        skill = DeepResearchSkill(researcher)
        monkeypatch.setattr(
            skill, "generate_search_queries",
            AsyncMock(return_value=[{"query": "topic", "researchGoal": "goal"}]),
        )
        await asyncio.wait_for(skill.deep_research("topic", breadth=1, depth=1), 0.1)
