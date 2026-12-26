"""Every image style must produce an internally consistent prompt.

The light style asked for "dark text elements" while the shared technical
requirements in the same prompt say "No text, labels, or watermarks", and
the shared AVOID list banned bright white backgrounds "(for dark mode)"
even in light/auto prompts that request a light background.
"""

import pytest

from gpt_researcher.llm_provider.image.image_generator import ImageGeneratorProvider


def _prompt(tmp_path, style: str) -> str:
    provider = ImageGeneratorProvider(
        model_name="models/gemini-2.5-flash-image",
        api_key="test-key",
        output_dir=str(tmp_path),
    )
    return provider._build_enhanced_prompt("Battery cooling", "", style)


@pytest.mark.parametrize("style", ["dark", "light", "auto"])
def test_no_style_requests_text(tmp_path, style):
    prompt = _prompt(tmp_path, style).lower()

    assert "no text, labels, or watermarks" in prompt
    assert "dark text elements" not in prompt
    assert "text elements" not in prompt


def test_light_style_keeps_contrast_without_text(tmp_path):
    prompt = _prompt(tmp_path, "light")

    assert "LIGHT MODE" in prompt
    assert "dark contrasting visual elements" in prompt
    # The dark-mode bright-white ban must not leak into a light prompt
    # that explicitly requests a clean white/light background.
    assert "Bright white backgrounds" not in prompt


def test_dark_style_keeps_bright_white_ban(tmp_path):
    prompt = _prompt(tmp_path, "dark")

    assert "DARK MODE" in prompt
    assert "Bright white backgrounds (for dark mode)" in prompt


def test_auto_style_has_no_dark_mode_ban(tmp_path):
    prompt = _prompt(tmp_path, "auto")

    assert "Bright white backgrounds" not in prompt
