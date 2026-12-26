import pytest

from gpt_researcher.utils.costs import _get_openai_pricing


@pytest.mark.parametrize(
    "model, expected",
    [
        ("gpt-5.6-sol", (5.0, 30.0)),
        ("gpt-5.3-codex", (1.75, 14.0)),
        ("gpt-5.2-pro", (21.0, 168.0)),
        ("gpt-5.2", (1.75, 14.0)),
        ("gpt-5-pro", (15.0, 120.0)),
        ("gpt-5-mini", (0.25, 2.0)),
        ("gpt-5", (1.25, 10.0)),
        ("o3-pro", (20.0, 80.0)),
        ("o3-mini", (1.1, 4.4)),
        ("o3", (2.0, 8.0)),
    ],
)
def test_specific_models_do_not_fall_through_to_the_base_price(model, expected):
    assert _get_openai_pricing(model) == expected
