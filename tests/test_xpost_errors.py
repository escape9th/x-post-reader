"""Offline tests for upstream-error handling in scripts/xpost.py.

No network: xpost.get is stubbed. Run with:
    python -m unittest discover -s tests
"""
import io
import json
import os
import sys
import unittest
import urllib.error
from unittest import mock

sys.path.insert(
    0, os.path.join(os.path.dirname(__file__), "..", "scripts"))
import xpost  # noqa: E402


def http_error(code, message=""):
    body = json.dumps({"code": code, "message": message}).encode()
    return urllib.error.HTTPError(
        "https://api.fxtwitter.com/2/x", code, "err", {}, io.BytesIO(body))


class SearchUnavailableTest(unittest.TestCase):
    def test_search_503_is_explicit_and_not_retried(self):
        stub = mock.Mock(side_effect=http_error(
            503, "X/Twitter search is unavailable due to current API limitations."))
        with mock.patch.object(xpost, "get", stub):
            with self.assertRaises(SystemExit) as cm:
                xpost.main(["search", "AI agent"])
        self.assertIn("search is currently unavailable", str(cm.exception))
        self.assertIn("not an empty result", str(cm.exception))
        self.assertEqual(stub.call_count, 1)  # feature disabled: no retry

    def test_search_users_503_is_explicit(self):
        stub = mock.Mock(side_effect=http_error(503, "unavailable"))
        with mock.patch.object(xpost, "get", stub):
            with self.assertRaises(SystemExit) as cm:
                xpost.main(["search-users", "OpenAI"])
        self.assertIn("search is currently unavailable", str(cm.exception))
        self.assertEqual(stub.call_count, 1)

    def test_search_404_still_means_no_results(self):
        stub = mock.Mock(side_effect=http_error(404))
        with mock.patch.object(xpost, "get", stub):
            xpost.main(["search", "something obscure"])  # exits normally


class TimelineRetryTest(unittest.TestCase):
    def test_transient_404_500_then_success(self):
        ok = json.dumps({"code": 200, "results": [
            {"id": "1", "text": "hi",
             "author": {"screen_name": "NASA"}}]}).encode()
        stub = mock.Mock(side_effect=[http_error(404), http_error(500), ok])
        with mock.patch.object(xpost, "get", stub), \
                mock.patch.object(xpost.time, "sleep", lambda s: None):
            xpost.main(["timeline", "NASA", "--count", "3"])
        self.assertEqual(stub.call_count, 3)

    def test_persistent_404_gives_clean_error_not_traceback(self):
        stub = mock.Mock(side_effect=http_error(404))
        with mock.patch.object(xpost, "get", stub), \
                mock.patch.object(xpost.time, "sleep", lambda s: None):
            with self.assertRaises(SystemExit) as cm:
                xpost.main(["timeline", "no_such_handle_xyz"])
        self.assertEqual(str(cm.exception), "error: HTTP 404")
        self.assertEqual(stub.call_count, 4)  # 1 try + 3 bounded retries

    def test_other_profile_404_is_not_retried(self):
        for command in ("media", "followers", "following"):
            with self.subTest(command=command):
                stub = mock.Mock(side_effect=http_error(404))
                with mock.patch.object(xpost, "get", stub), \
                     mock.patch.object(xpost.time, "sleep") as sleep:
                    with self.assertRaises(SystemExit) as cm:
                        xpost.main([command, "missing"])
                self.assertIn("HTTP 404", str(cm.exception))
                self.assertEqual(stub.call_count, 1)
                sleep.assert_not_called()

    def test_429_is_never_retried(self):
        stub = mock.Mock(side_effect=http_error(429, "rate limited"))
        with mock.patch.object(xpost, "get", stub):
            with self.assertRaises(SystemExit) as cm:
                xpost.main(["timeline", "NASA"])
        self.assertIn("HTTP 429", str(cm.exception))
        self.assertEqual(stub.call_count, 1)


if __name__ == "__main__":
    unittest.main()
