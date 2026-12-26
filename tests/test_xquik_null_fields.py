"""Regression tests for XquikSearch null-field handling.

The Xquik API can return an explicit JSON ``null`` for ``tweets`` (no
results) or for a tweet's ``author`` / ``text`` fields. ``dict.get(key,
default)`` only substitutes the default when the key is *absent*, not when
its value is ``None`` — so ``tweet.get("author", {})`` returns ``None`` for
``{"author": null}``. The subsequent ``author.get("username")`` /
``text[:120]`` then raise, and the broad ``except`` in ``search()`` swallows
the error and silently drops *every* result.
"""

import io
import json
import os
import unittest
from unittest.mock import patch

from gpt_researcher.retrievers.xquik.xquik import XquikSearch


class TestXquikNullFields(unittest.TestCase):
    def setUp(self):
        os.environ["XQUIK_API_KEY"] = "test-key"

    def _run_with_payload(self, payload):
        raw = json.dumps(payload).encode("utf-8")

        class FakeResp:
            def __enter__(self_inner):
                return self_inner

            def __exit__(self_inner, *a):
                return False

            def read(self_inner):
                return raw

        with patch("urllib.request.urlopen", return_value=FakeResp()):
            return XquikSearch("test query").search(max_results=5)

    def test_null_author_still_returns_result(self):
        results = self._run_with_payload(
            {"tweets": [{"author": None, "text": "hello world", "id": "1"}]}
        )
        self.assertEqual(len(results), 1)
        self.assertIn("@unknown", results[0]["title"])
        self.assertIn("hello world", results[0]["body"])

    def test_non_dict_author_preserves_surrounding_tweets(self):
        for author in ("alice", ["alice"]):
            with self.subTest(author=author):
                results = self._run_with_payload({
                    "tweets": [
                        {"id": "1", "text": "first", "author": {"username": "bob"}},
                        {"id": "2", "text": "middle", "author": author},
                        {"id": "3", "text": "last", "author": {"username": "eve"}},
                    ]
                })
                self.assertEqual(
                    [result["title"] for result in results],
                    ["@bob: first", "@unknown: middle", "@eve: last"],
                )

    def test_null_text_and_id_do_not_crash(self):
        results = self._run_with_payload(
            {"tweets": [{"author": {"username": "bob"}, "text": None, "id": None}]}
        )
        self.assertEqual(len(results), 1)
        self.assertIn("@bob", results[0]["title"])

    def test_non_string_text_keeps_surrounding_tweets(self):
        results = self._run_with_payload({
            "tweets": [
                {"id": "1", "text": "first"},
                {"id": "2", "text": {"bad": True}},
                {"id": "3", "text": ["not", "text"]},
                {"id": "4", "text": "last"},
            ]
        })

        self.assertEqual(
            [r["title"] for r in results],
            ["@unknown: first", "@unknown: ", "@unknown: ", "@unknown: last"],
        )
        self.assertTrue(results[1]["body"].startswith("\n\n["))
        self.assertTrue(results[2]["body"].startswith("\n\n["))

    def test_null_tweets_returns_empty_list(self):
        results = self._run_with_payload({"tweets": None})
        self.assertEqual(results, [])


if __name__ == "__main__":
    unittest.main()


    def test_non_list_tweets_returns_empty_list(self):
        results = self._run_with_payload({"tweets": "not-a-list"})
        self.assertEqual(results, [])

    def test_non_dict_tweet_rows_are_skipped(self):
        results = self._run_with_payload(
            {
                "tweets": [
                    "bad",
                    None,
                    {"author": {"username": "ok"}, "text": "good", "id": "9"},
                ]
            }
        )
        self.assertEqual(len(results), 1)
        self.assertIn("@ok", results[0]["title"])
