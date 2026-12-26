import importlib.util
import sys
import types
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch


ROOT = Path(__file__).resolve().parents[1]
MODULE_PATH = ROOT / "gpt_researcher" / "retrievers" / "openalex" / "openalex.py"


# Drop the stubs below once loaded, so they can't leak into later tests.
@patch.dict(sys.modules)
def _load():
    requests_mod = types.ModuleType("requests")
    class RequestException(Exception):
        pass
    requests_mod.RequestException = RequestException
    requests_mod.get = MagicMock()
    sys.modules["requests"] = requests_mod
    for key in list(sys.modules):
        if "openalex.openalex" in key:
            sys.modules.pop(key, None)
    spec = importlib.util.spec_from_file_location(
        "gpt_researcher.retrievers.openalex.openalex_testmod", MODULE_PATH
    )
    mod = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = mod
    spec.loader.exec_module(mod)
    return mod, requests_mod


class OpenAlexMalformedTests(unittest.TestCase):
    def test_skips_non_dict_and_guards_abstract(self):
        mod, requests_mod = _load()
        resp = MagicMock()
        resp.raise_for_status = MagicMock()
        resp.json.return_value = {
            "results": [
                {
                    "title": "Paper",
                    "id": "https://openalex.org/W1",
                    "abstract_inverted_index": {"hello": [0], "world": [1]},
                    "best_oa_location": {},
                    "primary_location": {},
                },
                "bad",
                {
                    "title": "Broken abstract",
                    "id": "https://openalex.org/W2",
                    "abstract_inverted_index": "not-a-dict",
                        "best_oa_location": {},
                    "primary_location": {},
                },
            ]
        }
        requests_mod.get.return_value = resp
        out = mod.OpenAlexSearch("q").search()
        self.assertEqual(out[0]["href"], "https://openalex.org/W1")
        self.assertEqual(out[0]["body"], "hello world")
        self.assertEqual(out[1]["href"], "https://openalex.org/W2")
        self.assertEqual(out[1]["body"], "Abstract not available")

    def test_malformed_links_fall_back_without_losing_other_works(self):
        mod, requests_mod = _load()
        landing = "https://example.com/paper"
        requests_mod.get.return_value.json.return_value = {
            "results": [
                {
                    "best_oa_location": {"pdf_url": ["unexpected"]},
                    "primary_location": {"landing_page_url": landing},
                    "id": "https://openalex.org/W1",
                },
                {
                    "best_oa_location": {"pdf_url": "  "},
                    "primary_location": {"landing_page_url": {"url": landing}},
                    "id": "https://openalex.org/W2",
                },
                {"id": ["unexpected"]},
                {"id": "  "},
                {"id": "https://openalex.org/W3"},
            ]
        }

        results = mod.OpenAlexSearch("q").search()

        self.assertEqual(
            [item["href"] for item in results],
            [landing, "https://openalex.org/W2", "https://openalex.org/W3"],
        )

    def test_non_dict_payload(self):
        mod, requests_mod = _load()
        resp = MagicMock()
        resp.raise_for_status = MagicMock()
        resp.json.return_value = ["nope"]
        requests_mod.get.return_value = resp
        self.assertEqual(mod.OpenAlexSearch("q").search(), [])

    def test_malformed_json_returns_empty(self):
        mod, requests_mod = _load()
        resp = MagicMock()
        resp.raise_for_status = MagicMock()
        resp.json.side_effect = ValueError("invalid json")
        requests_mod.get.return_value = resp

        self.assertEqual(mod.OpenAlexSearch("q").search(), [])


if __name__ == "__main__":
    unittest.main()


    def test_list_best_oa_location_falls_back_to_id(self):
        """OpenAlex can return a non-dict location envelope; never AttributeError."""
        mod, requests_mod = _load()
        resp = MagicMock()
        resp.raise_for_status = MagicMock()
        resp.json.return_value = {
            "results": [
                {
                    "title": "Odd OA",
                    "id": "https://openalex.org/W3",
                    "abstract_inverted_index": None,
                    "best_oa_location": [{"pdf_url": "https://example.com/x.pdf"}],
                    "primary_location": "not-a-dict",
                },
            ]
        }
        requests_mod.get.return_value = resp
        out = mod.OpenAlexSearch("q").search()
        self.assertEqual(len(out), 1)
        self.assertEqual(out[0]["href"], "https://openalex.org/W3")
