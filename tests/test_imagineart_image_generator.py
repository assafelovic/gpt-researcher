"""ImagineArt image provider: mocked contract tests.

No live ImagineArt generation runs here. The provider's HTTP layer
(``_request_json`` / ``_download_image``) is replaced with scripted
responses shaped like the real API envelope
(``{"status": "success", "data": {...}}``), covering submit, poll,
success, failure, timeout, and the no-key path.
"""

import types

import pytest

from gpt_researcher.llm_provider.image import imagineart_image_generator as ia
from gpt_researcher.llm_provider.image.imagineart_image_generator import (
    ImagineArtImageGeneratorProvider,
)


def _provider(tmp_path, monkeypatch, responses):
    """Provider whose API calls replay ``responses`` in order."""
    monkeypatch.setattr(ia, "POLL_INTERVAL_SECONDS", 0)
    provider = ImagineArtImageGeneratorProvider(
        api_key="test-key", output_dir=str(tmp_path)
    )
    calls = []

    async def fake_request(method, path, payload=None):
        calls.append((method, path, payload))
        return responses.pop(0)

    async def fake_download(url):
        return b"PNG-BYTES"

    provider._request_json = fake_request
    provider._download_image = fake_download
    return provider, calls


@pytest.mark.asyncio
async def test_submit_poll_completed_saves_image(monkeypatch, tmp_path):
    provider, calls = _provider(
        tmp_path,
        monkeypatch,
        [
            {"id": "gen-1", "status": "queued"},
            {"id": "gen-1", "status": "processing"},
            {
                "id": "gen-1",
                "status": "completed",
                "images": [{"url": "https://example.com/a.png"}],
            },
        ],
    )

    results = await provider.generate_image(
        prompt="Solar panel diagram", research_id="r1"
    )

    assert len(results) == 1
    assert results[0]["url"].startswith("/outputs/images/r1/img_")
    assert results[0]["alt_text"] == "Illustration: Solar panel diagram"
    with open(results[0]["path"], "rb") as fh:
        assert fh.read() == b"PNG-BYTES"
    # Submit shape: model + input, default model, landscape default.
    method, path, payload = calls[0]
    assert (method, path) == ("POST", "/image/generate")
    assert payload == {
        "model": "imagineart-2.0",
        "input": {"prompt": "Solar panel diagram", "aspect_ratio": "16:9"},
    }
    assert calls[1][1] == "/generations/gen-1/status"


@pytest.mark.asyncio
async def test_failed_generation_returns_no_images(monkeypatch, tmp_path):
    provider, _ = _provider(
        tmp_path,
        monkeypatch,
        [
            {"id": "gen-2", "status": "queued"},
            {"id": "gen-2", "status": "failed", "message": "prompt rejected"},
        ],
    )
    assert await provider.generate_image(prompt="x") == []


@pytest.mark.asyncio
async def test_polling_timeout_returns_no_images(monkeypatch, tmp_path):
    monkeypatch.setattr(ia, "MAX_POLL_ATTEMPTS", 2)
    provider, _ = _provider(
        tmp_path,
        monkeypatch,
        [{"id": "gen-3", "status": "processing"}] * 3,
    )
    assert await provider.generate_image(prompt="x") == []


@pytest.mark.asyncio
async def test_no_api_key_skips_generation(monkeypatch, tmp_path):
    monkeypatch.delenv("IMAGINE_API_KEY", raising=False)
    provider = ImagineArtImageGeneratorProvider(output_dir=str(tmp_path))
    assert provider.is_available() is False
    assert await provider.generate_image(prompt="x") == []


def test_gemini_default_model_name_falls_back(monkeypatch, tmp_path):
    # IMAGE_GENERATION_MODEL defaults to a Gemini model name; switching
    # only the provider must not send that id to ImagineArt.
    provider = ImagineArtImageGeneratorProvider(
        model_id="models/gemini-2.5-flash-image",
        api_key="test-key",
        output_dir=str(tmp_path),
    )
    assert provider.model_id == "imagineart-2.0"


def test_from_config_requires_imagineart_provider(tmp_path):
    config = types.SimpleNamespace(
        image_generation_enabled=True,
        image_generation_provider="imagineart",
        image_generation_model="imagineart-1.5",
    )
    provider = ImagineArtImageGeneratorProvider.from_config(config)
    assert provider is not None
    assert provider.model_id == "imagineart-1.5"

    config.image_generation_provider = "google"
    assert ImagineArtImageGeneratorProvider.from_config(config) is None
