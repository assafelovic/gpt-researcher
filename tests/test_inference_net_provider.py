"""Unit tests for the Inference.net LLM provider.

These tests construct the provider object with a dummy key and assert it
points at the Inference.net OpenAI-compatible endpoint without network calls.
"""
import os
import unittest

from gpt_researcher.llm_provider.generic.base import (
    GenericLLMProvider,
    _SUPPORTED_PROVIDERS as LLM_PROVIDERS,
)

INFERENCE_NET_BASE_URL = "https://api.inference.net/v1"


class TestInferenceNetProvider(unittest.TestCase):
    def setUp(self):
        self._orig = {
            k: os.environ.get(k)
            for k in ("INFERENCE_NET_API_KEY", "INFERENCE_NET_BASE_URL")
        }
        os.environ["INFERENCE_NET_API_KEY"] = "test-key"
        os.environ.pop("INFERENCE_NET_BASE_URL", None)

    def tearDown(self):
        for k, v in self._orig.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v

    def test_inference_net_registered_for_llm(self):
        self.assertIn("inference_net", LLM_PROVIDERS)

    def test_llm_construction_uses_default_base_url(self):
        provider = GenericLLMProvider.from_provider(
            "inference_net", model="deepseek-v4.1-flash-1017", verbose=False
        )
        self.assertEqual(str(provider.llm.openai_api_base), INFERENCE_NET_BASE_URL)

    def test_base_url_can_be_overridden(self):
        os.environ["INFERENCE_NET_BASE_URL"] = "https://proxy.example.com/v1"
        provider = GenericLLMProvider.from_provider(
            "inference_net", model="moonshotai/kimi-k3.1-pro", verbose=False
        )
        self.assertEqual(
            str(provider.llm.openai_api_base), "https://proxy.example.com/v1"
        )

    def test_llm_requires_api_key(self):
        os.environ.pop("INFERENCE_NET_API_KEY", None)
        with self.assertRaises(KeyError):
            GenericLLMProvider.from_provider(
                "inference_net", model="glm-5.3", verbose=False
            )


if __name__ == "__main__":
    unittest.main()
