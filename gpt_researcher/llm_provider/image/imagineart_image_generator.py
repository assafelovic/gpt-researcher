"""ImagineArt image generation provider for GPT Researcher.

This module provides image generation via the ImagineArt API, as an
alternative to the default Google provider for report illustrations.

API docs: https://api.imagine.art/v1 (public model catalog at /models)
"""

import asyncio
import hashlib
import logging
import os
import uuid
from pathlib import Path
from typing import Any, Dict, List, Optional

logger = logging.getLogger(__name__)

BASE_URL = "https://api.imagine.art/v1"
MAX_POLL_ATTEMPTS = 40
POLL_INTERVAL_SECONDS = 3
# The public catalog caps prompts at 2000 characters for imagineart-2.0.
MAX_PROMPT_LENGTH = 2000


class ImagineArtImageGeneratorProvider:
    """Provider for generating images using the ImagineArt API.

    Generation is asynchronous: submit a job, then poll its status
    until it completes or fails. Auth is a Bearer token.

    Attributes:
        model_id: The ImagineArt model to use (default: "imagineart-2.0").
        api_key: ImagineArt API key, from the IMAGINE_API_KEY env var
            unless passed explicitly.
        output_dir: Directory to save generated images.
    """

    DEFAULT_MODEL = "imagineart-2.0"

    def __init__(
        self,
        model_id: Optional[str] = None,
        api_key: Optional[str] = None,
        output_dir: str = "outputs",
    ):
        # The shared IMAGE_GENERATION_MODEL config defaults to a Gemini
        # model name ("models/gemini-..."). If the provider was switched
        # to ImagineArt without changing the model, fall back to our
        # default instead of sending a model id the API will reject.
        if model_id and "/" in model_id:
            logger.warning(
                f"Ignoring non-ImagineArt model '{model_id}'; "
                f"using '{self.DEFAULT_MODEL}'. Set IMAGE_GENERATION_MODEL "
                "to an ImagineArt model id to override."
            )
            model_id = None
        self.model_id = model_id or self.DEFAULT_MODEL
        self.api_key = api_key or os.getenv("IMAGINE_API_KEY")
        self.output_dir = Path(output_dir)

        if not self.api_key:
            logger.warning(
                "No ImagineArt API key found. Set IMAGINE_API_KEY "
                "environment variable to enable image generation."
            )

    def _ensure_output_dir(self, research_id: str = "") -> Path:
        path = (
            self.output_dir / "images" / research_id
            if research_id
            else self.output_dir / "images"
        )
        path.mkdir(parents=True, exist_ok=True)
        return path

    def _generate_filename(self, prompt: str, index: int = 0) -> str:
        # Prompt hash + per-call index collide across independent calls
        # that share a prompt; the random suffix keeps each image separate.
        prompt_hash = hashlib.md5(prompt.encode()).hexdigest()[:8]
        return f"img_{prompt_hash}_{index}_{uuid.uuid4().hex[:8]}.png"

    async def _request_json(
        self, method: str, path: str, payload: Optional[Dict[str, Any]] = None
    ) -> Dict[str, Any]:
        """Call the ImagineArt API and return the unwrapped ``data`` object."""
        url = f"{BASE_URL}{path}"
        headers = {"Authorization": f"Bearer {self.api_key}"}
        try:
            import aiohttp

            async with aiohttp.ClientSession(headers=headers) as session:
                async with session.request(
                    method,
                    url,
                    json=payload,
                    timeout=aiohttp.ClientTimeout(total=30),
                ) as resp:
                    body = await resp.json()
        except ImportError:
            import requests

            response = await asyncio.to_thread(
                requests.request, method, url, json=payload, headers=headers, timeout=30
            )
            body = response.json()

        if not isinstance(body, dict) or body.get("status") == "error":
            message = (
                body.get("message") or body.get("error")
                if isinstance(body, dict)
                else None
            )
            raise RuntimeError(message or "ImagineArt API error")
        data = body.get("data")
        if not isinstance(data, dict):
            raise RuntimeError("ImagineArt API returned an unexpected response")
        return data

    async def _download_image(self, url: str) -> bytes:
        """Download image from URL asynchronously."""
        try:
            import aiohttp

            async with aiohttp.ClientSession() as session:
                async with session.get(url, timeout=aiohttp.ClientTimeout(total=30)) as resp:
                    resp.raise_for_status()
                    return await resp.read()
        except ImportError:
            import requests

            response = await asyncio.to_thread(requests.get, url, timeout=30)
            response.raise_for_status()
            return response.content

    @staticmethod
    def _image_urls(generation: Dict[str, Any]) -> List[str]:
        urls = []
        for item in generation.get("images") or []:
            url = item.get("url") if isinstance(item, dict) else item
            if isinstance(url, str) and url:
                urls.append(url)
        return urls

    async def _generate_one(self, prompt: str, aspect_ratio: str) -> List[str]:
        """Submit one generation job and poll until it finishes."""
        generation = await self._request_json(
            "POST",
            "/image/generate",
            {
                "model": self.model_id,
                "input": {"prompt": prompt, "aspect_ratio": aspect_ratio},
            },
        )
        generation_id = generation.get("id")
        if not generation_id:
            raise RuntimeError("ImagineArt API did not return a generation id")

        for _ in range(MAX_POLL_ATTEMPTS):
            status = generation.get("status")
            if status == "completed":
                urls = self._image_urls(generation)
                if not urls:
                    raise RuntimeError(
                        "ImagineArt generation completed without any image URL"
                    )
                return urls
            if status == "failed":
                raise RuntimeError(
                    generation.get("message")
                    or generation.get("error")
                    or "ImagineArt generation failed"
                )
            await asyncio.sleep(POLL_INTERVAL_SECONDS)
            generation = await self._request_json(
                "GET", f"/generations/{generation_id}/status"
            )

        raise TimeoutError("ImagineArt image generation timed out after polling.")

    async def generate_image(
        self,
        prompt: str,
        context: str = "",
        research_id: str = "",
        aspect_ratio: str = "16:9",
        num_images: int = 1,
        style: str = "dark",
    ) -> List[Dict[str, Any]]:
        """Generate images using the ImagineArt API.

        Args:
            prompt: The image generation prompt.
            context: Additional context (appended to prompt).
            research_id: Research ID for organizing output directories.
            aspect_ratio: Aspect ratio passed to the model. The default
                model supports 16:9, 1:1, 9:16, 4:3, 3:4, 2:3, 3:2,
                21:9, 4:5 and 5:4.
            num_images: Number of images to generate (1-4). Each image
                is its own generation job, run in parallel.
            style: Ignored (prompt controls style directly).

        Returns:
            List of dicts with path, url, prompt, and alt_text keys.
        """
        if not self.api_key:
            logger.warning("No ImagineArt API key set; skipping image generation.")
            return []

        output_path = self._ensure_output_dir(research_id)
        full_prompt = f"{prompt}. {context}" if context else prompt
        full_prompt = full_prompt[:MAX_PROMPT_LENGTH]
        count = min(max(1, num_images), 4)

        outcomes = await asyncio.gather(
            *(self._generate_one(full_prompt, aspect_ratio) for _ in range(count)),
            return_exceptions=True,
        )
        image_urls: List[str] = []
        for outcome in outcomes:
            if isinstance(outcome, Exception):
                logger.error(f"ImagineArt image generation failed: {outcome}")
            else:
                image_urls.extend(outcome)

        results = []
        for i, url in enumerate(image_urls[:num_images]):
            try:
                image_bytes = await self._download_image(url)
                filename = self._generate_filename(prompt, i)
                filepath = output_path / filename
                with open(filepath, "wb") as fh:
                    fh.write(image_bytes)

                absolute_path = filepath.resolve()
                web_url = (
                    f"/outputs/images/{research_id}/{filename}"
                    if research_id
                    else f"/outputs/images/{filename}"
                )
                results.append(
                    {
                        "path": str(absolute_path),
                        "url": web_url,
                        "absolute_url": str(absolute_path),
                        "prompt": prompt,
                        "alt_text": f"Illustration: {prompt[:120]}",
                    }
                )
                logger.info(f"ImagineArt image saved to: {filepath}")
            except Exception as exc:
                logger.error(f"Failed to download image {i}: {exc}")

        return results

    def is_available(self) -> bool:
        """Return True if the API key is configured."""
        return bool(self.api_key)

    @classmethod
    def from_config(cls, config) -> Optional["ImagineArtImageGeneratorProvider"]:
        """Create an ImagineArtImageGeneratorProvider from a Config object."""
        enabled = getattr(config, "image_generation_enabled", False)
        provider = getattr(config, "image_generation_provider", "google")
        if not enabled or provider != "imagineart":
            return None
        model = getattr(config, "image_generation_model", None)
        return cls(model_id=model)
