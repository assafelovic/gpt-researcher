"""Regression tests for #2472.

PDF export rewrote literal Markdown image paths inside code examples
(inline code, fenced blocks, indented blocks), leaking the generating
machine's absolute paths into the exported report. Only real images
outside code should be resolved to absolute paths.
"""
import importlib.util
import os
import sys
import types

for _name in ("aiofiles", "mistune"):
    if importlib.util.find_spec(_name) is None:
        sys.modules.setdefault(_name, types.ModuleType(_name))

from backend.utils import _preprocess_images_for_pdf

IMG = "![Chart](/outputs/images/chart.png)"
ABS_IMG = "![Chart]({})".format(
    os.path.join(os.path.abspath("."), "outputs/images/chart.png")
)


def test_real_image_is_resolved():
    assert _preprocess_images_for_pdf(f"Report\n\n{IMG}\n") == f"Report\n\n{ABS_IMG}\n"


def test_fenced_code_block_is_left_literal():
    text = f"Fenced\n\n```markdown\n{IMG}\n```\n\n{IMG}\n"
    expected = f"Fenced\n\n```markdown\n{IMG}\n```\n\n{ABS_IMG}\n"
    assert _preprocess_images_for_pdf(text) == expected


def test_tilde_fence_is_left_literal():
    text = f"~~~\n{IMG}\n~~~~\n{IMG}"
    assert _preprocess_images_for_pdf(text) == f"~~~\n{IMG}\n~~~~\n{ABS_IMG}"


def test_inline_code_span_is_left_literal():
    text = f"Inline `{IMG}` and {IMG}\n"
    assert _preprocess_images_for_pdf(text) == f"Inline `{IMG}` and {ABS_IMG}\n"


def test_double_backtick_span_with_single_backticks_inside():
    text = f"``code `{IMG}` more`` {IMG}"
    assert _preprocess_images_for_pdf(text) == f"``code `{IMG}` more`` {ABS_IMG}"


def test_indented_code_block_is_left_literal():
    text = f"Indented\n\n    {IMG}\n\n{IMG}\n"
    expected = f"Indented\n\n    {IMG}\n\n{ABS_IMG}\n"
    assert _preprocess_images_for_pdf(text) == expected


def test_indented_line_continuing_a_paragraph_is_still_an_image():
    # Indented code cannot interrupt a paragraph in Markdown.
    text = f"Para line\n    {IMG}\n"
    assert _preprocess_images_for_pdf(text) == f"Para line\n    {ABS_IMG}\n"


def test_unmatched_backtick_does_not_protect_following_image():
    text = f"unmatched ` tick {IMG}"
    assert _preprocess_images_for_pdf(text) == f"unmatched ` tick {ABS_IMG}"
