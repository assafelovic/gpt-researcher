"""PDF image preprocessing must not rewrite code examples (#2472)."""

import os

import pytest

from backend.utils import _preprocess_images_for_pdf

EXAMPLE = "![Chart](/outputs/images/chart.png)"


@pytest.mark.parametrize(
    "report",
    [
        f"```markdown\n{EXAMPLE}\n```",
        f"~~~\n{EXAMPLE}\n~~~",
        f"Inline `{EXAMPLE}` example",
        f"Paragraph\n\n    {EXAMPLE}\n",
        f"<pre><code>{EXAMPLE}</code></pre>",
        f"<pre>\n{EXAMPLE}\n</pre>",
    ],
)
def test_image_syntax_in_code_is_preserved(report):
    assert _preprocess_images_for_pdf(report).count(EXAMPLE) == 1


def test_real_image_is_still_rewritten():
    out = _preprocess_images_for_pdf(f"Report\n\n{EXAMPLE}")
    assert EXAMPLE not in out
    assert os.path.join("outputs", "images", "chart.png") in out


def test_mixed_real_and_code_images():
    report = f"{EXAMPLE}\n\n```markdown\n{EXAMPLE}\n```\n\n`{EXAMPLE}`"
    out = _preprocess_images_for_pdf(report)
    # The two code examples keep their literal path; the real image is
    # rewritten to an absolute path.
    assert out.count(EXAMPLE) == 2
    assert out.count(os.path.join("outputs", "images", "chart.png")) == 3
