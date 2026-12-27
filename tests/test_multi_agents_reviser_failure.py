import pytest

from multi_agents.agents import reviser


@pytest.mark.parametrize(
    "response",
    [
        None, {}, {"revision_notes": "done"}, {"draft": None}, [],
        {"draft": "  "}, {"draft": {"Solar": None}}, {"draft": {"Solar": "  "}},
        {"draft": ["not a section"]}, {"draft": {"Solar": "Updated", "Wind": None}},
    ],
    ids=[
        "model-error", "empty", "no-draft-key", "null-draft", "not-a-dict",
        "blank", "null-section", "blank-section", "list", "partial",
    ],
)
async def test_failed_revision_keeps_previous_draft(monkeypatch, response):
    async def fake_call_model(*args, **kwargs):
        return response

    monkeypatch.setattr(reviser, "call_model", fake_call_model)
    draft = {"Solar": "researched section"}
    state = {"task": {"verbose": True}, "draft": draft, "review": "add sources"}

    out = await reviser.ReviserAgent().run(state)

    assert out == {"draft": draft}


@pytest.mark.parametrize("draft", ["Revised text", {"Solar": "Revised text"}])
async def test_usable_revision_replaces_previous_draft(monkeypatch, draft):
    async def fake_call_model(*args, **kwargs):
        return {"draft": draft, "revision_notes": "Added sources"}

    monkeypatch.setattr(reviser, "call_model", fake_call_model)
    state = {"task": {}, "draft": {"Solar": "original"}, "review": "add sources"}
    out = await reviser.ReviserAgent().run(state)
    assert out == {"draft": draft, "revision_notes": "Added sources"}
