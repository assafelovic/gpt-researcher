import pytest


@pytest.mark.asyncio
async def test_call_model_gives_reasoning_models_the_smart_token_budget(monkeypatch):
    from gpt_researcher.config.config import Config
    from multi_agents.agents.utils import llms

    seen = {}

    async def fake_completion(**kwargs):
        seen.update(kwargs)
        return '{"introduction": "Intro", "conclusion": "End"}'

    monkeypatch.setattr(llms, "create_chat_completion", fake_completion)
    result = await llms.call_model([{"role": "user", "content": "Write it"}], "gpt-5.4", response_format="json")

    cfg = Config()
    assert seen["max_tokens"] == cfg.smart_token_limit
    assert seen["reasoning_effort"] == cfg.reasoning_effort
    assert result == {"introduction": "Intro", "conclusion": "End"}


@pytest.mark.asyncio
async def test_writer_explains_an_empty_model_answer(monkeypatch):
    from multi_agents.agents import writer as writer_module

    async def nothing(*args, **kwargs):
        return None

    monkeypatch.setattr(writer_module, "call_model", nothing)
    agent = writer_module.WriterAgent()
    state = {"title": "Heat", "research_data": [], "task": {"model": "gpt-5.4", "verbose": False}}
    with pytest.raises(RuntimeError, match="returned no introduction and conclusion"):
        await agent.run(state)


@pytest.mark.asyncio
@pytest.mark.parametrize("agent_name", ["reviewer", "fact_checker"])
@pytest.mark.parametrize("response", [None, "", "  ", 123, "None", "Cite sources"])
async def test_review_requires_usable_model_response(monkeypatch, agent_name, response):
    from multi_agents.agents import reviewer, fact_checker

    module = reviewer if agent_name == "reviewer" else fact_checker

    async def model(*args, **kwargs):
        return response

    monkeypatch.setattr(module, "call_model", model)
    agent = module.ReviewerAgent() if agent_name == "reviewer" else module.FactCheckerAgent()
    state = {"task": {"model": "test", "follow_guidelines": True},
             "draft_revision_count": 2, "fact_check_revision_count": 2}
    if not isinstance(response, str) or not response.strip():
        with pytest.raises(RuntimeError, match="usable review"):
            await agent.run(state)
    else:
        result = await agent.run(state)
        key = "review" if agent_name == "reviewer" else "fact_check_notes"
        count = "draft_revision_count" if agent_name == "reviewer" else "fact_check_revision_count"
        assert result[key] == (None if response == "None" else response)
        assert result.get(count) == (None if response == "None" else 3)


@pytest.mark.asyncio
@pytest.mark.parametrize("agent_name", ["reviewer", "fact_checker"])
async def test_review_failure_stops_workflow(monkeypatch, agent_name):
    from types import SimpleNamespace
    from multi_agents.agents import reviewer, fact_checker, EditorAgent, ChiefEditorAgent

    async def empty(*args, **kwargs):
        return None

    async def node(state):
        return {}

    async def research(state):
        return {"draft": {"body": "draft"}}

    async def publisher(state):
        pytest.fail("publisher must not run after failed review")

    task = {"model": "test", "follow_guidelines": True}
    if agent_name == "reviewer":
        monkeypatch.setattr(reviewer, "call_model", empty)
        editor = EditorAgent()
        monkeypatch.setattr(editor, "_initialize_agents", lambda: {
            "research": SimpleNamespace(run_depth_research=research),
            "reviewer": reviewer.ReviewerAgent(),
            "reviser": SimpleNamespace(run=node),
        })
        with pytest.raises(RuntimeError, match="usable review"):
            await editor.run_parallel_research({"task": task, "sections": ["one"], "title": "title"})
    else:
        monkeypatch.setattr(fact_checker, "call_model", empty)
        monkeypatch.setattr(ChiefEditorAgent, "_create_output_directory", lambda self: "")
        chief = ChiefEditorAgent(task)
        graph = chief._create_workflow({
            "research": SimpleNamespace(run_initial_research=node),
            "editor": SimpleNamespace(plan_research=node, run_parallel_research=node),
            "human": SimpleNamespace(review_plan=node),
            "writer": SimpleNamespace(run=node),
            "fact_checker": fact_checker.FactCheckerAgent(),
            "visualizer": SimpleNamespace(run=node),
            "publisher": SimpleNamespace(run=publisher),
        })
        with pytest.raises(RuntimeError, match="usable review"):
            await graph.compile().ainvoke({"task": task})
