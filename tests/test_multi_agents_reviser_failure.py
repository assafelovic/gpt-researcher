import pytest

from multi_agents.agents import reviser


@pytest.mark.parametrize(
    "response",
    [None, {}, {"revision_notes": "done"}, {"draft": None}, []],
    ids=["model-error", "empty", "no-draft-key", "null-draft", "not-a-dict"],
)
async def test_failed_revision_keeps_previous_draft(monkeypatch, response):
    async def fake_call_model(*args, **kwargs):
        return response

    monkeypatch.setattr(reviser, "call_model", fake_call_model)
    draft = {"Solar": "researched section"}
    state = {"task": {"verbose": True}, "draft": draft, "review": "add sources"}

    out = await reviser.ReviserAgent().run(state)

    assert out == {"draft": draft}
