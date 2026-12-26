import pytest

from evals.simple_evals.simpleqa_eval import parse_grade


@pytest.mark.parametrize(
    "reply, grade",
    [
        ("A", "CORRECT"),
        ("A.", "CORRECT"),
        ("**B**", "INCORRECT"),
        ("INCORRECT", "INCORRECT"),
        ("B: INCORRECT", "INCORRECT"),
        ("CORRECT", "CORRECT"),
        ("C: NOT_ATTEMPTED", "NOT_ATTEMPTED"),
        ("NOT ATTEMPTED", "NOT_ATTEMPTED"),
        ("CORRECT or INCORRECT", "NOT_ATTEMPTED"),
        ("", "NOT_ATTEMPTED"),
    ],
)
def test_parse_grade(reply, grade):
    assert parse_grade(reply) == grade
