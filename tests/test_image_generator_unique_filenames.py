"""Two illustrations sharing a prompt must not overwrite each other.

``plan_and_generate_images`` calls ``generate_image`` once per planned
illustration with ``num_images=1``, so the per-call index always starts at
0. The Gemini path named files from the original prompt hash only, so two
illustrations with the same prompt but different contexts resolved to the
same path and the second write replaced the first image, leaving both
records pointing at one file.
"""

import sys
import types
from pathlib import Path

import pytest

from gpt_researcher.llm_provider.image.image_generator import ImageGeneratorProvider
from gpt_researcher.llm_provider.image.modelslab_image_generator import (
    ModelsLabImageGeneratorProvider,
)


def _stub_genai(monkeypatch) -> None:
    """Answer with red bytes for the 2024 context, blue for 2025."""

    class _Models:
        @staticmethod
        def generate_content(model, contents):  # noqa: ARG004 - signature parity
            payload = b"RED" if "2024" in contents else b"BLUE"
            part = types.SimpleNamespace(
                inline_data=types.SimpleNamespace(data=payload, mime_type="image/png")
            )
            content = types.SimpleNamespace(parts=[part])
            return types.SimpleNamespace(
                candidates=[types.SimpleNamespace(content=content)]
            )

    class _Client:
        def __init__(self, api_key=None):
            self.models = _Models()

    genai_pkg = types.ModuleType("google.genai")
    genai_pkg.Client = _Client
    google_pkg = types.ModuleType("google")
    google_pkg.genai = genai_pkg
    monkeypatch.setitem(sys.modules, "google", google_pkg)
    monkeypatch.setitem(sys.modules, "google.genai", genai_pkg)


@pytest.mark.asyncio
async def test_same_prompt_different_context_keeps_both_images(monkeypatch, tmp_path):
    _stub_genai(monkeypatch)
    provider = ImageGeneratorProvider(
        model_name="models/gemini-2.5-flash-image",
        api_key="test-key",
        output_dir=str(tmp_path),
    )

    first = await provider.generate_image(
        prompt="Revenue trend", context="Revenue statistics for 2024", research_id="annual"
    )
    second = await provider.generate_image(
        prompt="Revenue trend", context="Revenue statistics for 2025", research_id="annual"
    )

    assert first[0]["path"] != second[0]["path"]
    assert first[0]["url"] != second[0]["url"]
    assert Path(first[0]["path"]).read_bytes() == b"RED"
    assert Path(second[0]["path"]).read_bytes() == b"BLUE"


def test_generated_filenames_are_unique_per_call(tmp_path):
    gemini = ImageGeneratorProvider(api_key="test-key", output_dir=str(tmp_path))
    modelslab = ModelsLabImageGeneratorProvider(api_key="test-key", output_dir=str(tmp_path))

    assert gemini._generate_image_filename("same", 0) != gemini._generate_image_filename("same", 0)
    assert modelslab._generate_filename("same", 0) != modelslab._generate_filename("same", 0)
