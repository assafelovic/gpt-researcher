from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from evals.quality_eval.base import EvalSample
from evals.quality_eval.suite import SubtopicCoverageMetric


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("verdict", "expected_score"),
    [
        ('{"covered": false}', 0.5),
        ('{"covered": "false"}', None),
        ("{}", None),
        ("malformed", None),
    ],
)
async def test_subtopic_coverage_requires_boolean_verdicts(verdict, expected_score):
    grader = SimpleNamespace(
        ainvoke=AsyncMock(
            side_effect=[
                SimpleNamespace(content='["availability", "pricing"]'),
                SimpleNamespace(content='{"covered": true}'),
                SimpleNamespace(content=verdict),
            ]
        )
    )

    result = await SubtopicCoverageMetric().measure(
        EvalSample(
            query="Compare pricing and availability", report="The product is in stock."
        ),
        grader,
    )

    assert result.score == expected_score
    assert result.skipped is (expected_score is None)
    if result.skipped:
        assert result.reason == "No boolean coverage verdict for 1 subtopic(s)"
    else:
        assert result.breakdown["covered"] == ["availability"]
        assert result.breakdown["missing"] == ["pricing"]
