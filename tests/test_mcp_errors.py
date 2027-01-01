"""Exercise the registered MCP tools without contacting upstream."""
import importlib.util
import json
from pathlib import Path
import unittest
from unittest import mock

from test_xpost_errors import http_error

try:
    from mcp.server.fastmcp.exceptions import ToolError
except ImportError:
    ToolError = None

@unittest.skipIf(ToolError is None, "install mcp<2 to test MCP tools")
class MCPErrorTest(unittest.IsolatedAsyncioTestCase):
    @classmethod
    def setUpClass(cls):
        spec = importlib.util.spec_from_file_location(
            "xpost_mcp_server", Path(__file__).resolve().parents[1] / "mcp" / "server.py"
        )
        cls.server = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(cls.server)

    async def call(self, name, **args):
        result = await self.server.mcp.call_tool(name, args)
        # FastMCP v1 versions return content or (content, structured content).
        content = result[0] if isinstance(result, tuple) else result
        return json.loads(content[0].text)

    async def test_search_503_is_tool_error_and_not_retried(self):
        for name in ("search", "search_users"):
            with self.subTest(tool=name):
                stub = mock.Mock(side_effect=http_error(503, "unavailable"))
                with mock.patch.object(self.server.xpost, "get", stub):
                    with self.assertRaisesRegex(ToolError, "not an empty result"):
                        await self.call(name, query="test")
                self.assertEqual(stub.call_count, 1)

    async def test_successful_empty_result_is_not_error(self):
        for name, key in (("search", "results"), ("search_users", "users")):
            with self.subTest(tool=name):
                with mock.patch.object(self.server.xpost, "get", return_value=b'{"results": []}'):
                    self.assertEqual((await self.call(name, query="test"))[key], [])

    async def test_search_404_is_distinct_from_503(self):
        for name, key in (("search", "results"), ("search_users", "users")):
            with self.subTest(tool=name):
                with mock.patch.object(self.server.xpost, "get", side_effect=http_error(404)):
                    result = await self.call(name, query="test")
                self.assertEqual(result[key], [])
                self.assertIn("note", result)

    async def test_other_search_http_error_is_not_empty(self):
        with mock.patch.object(self.server.xpost, "get", side_effect=http_error(429, "rate limited")):
            with self.assertRaisesRegex(ToolError, "HTTP 429"):
                await self.call("search", query="test")

    async def test_people_lists_accept_flat_and_wrapped_users(self):
        user = {"screen_name": "SpaceX", "followers": 1}
        for name, key, args in (
            ("get_followers", "followers", {"handle": "NASA"}),
            ("get_following", "following", {"handle": "NASA"}),
            ("search_users", "users", {"query": "SpaceX"}),
        ):
            for item in (user, {"user": user}):
                with self.subTest(tool=name, item=item):
                    body = json.dumps({"results": [item]}).encode()
                    with mock.patch.object(self.server.xpost, "get", return_value=body):
                        result = await self.call(name, **args)
                    self.assertEqual(result[key], [user])

    async def test_media_and_people_404_do_not_retry(self):
        for name in ("get_media", "get_following", "get_followers"):
            with self.subTest(tool=name):
                stub = mock.Mock(side_effect=http_error(404))
                with mock.patch.object(self.server.xpost, "get", stub), \
                     mock.patch.object(self.server.xpost.time, "sleep") as sleep:
                    with self.assertRaises(ToolError):
                        await self.call(name, handle="missing")
                self.assertEqual(stub.call_count, 1)
                sleep.assert_not_called()

    async def test_timeline_transient_error_recovers(self):
        stub = mock.Mock(side_effect=[http_error(404), b'{"results": []}'])
        with mock.patch.object(self.server.xpost, "get", stub), \
             mock.patch.object(self.server.xpost.time, "sleep"):
            self.assertEqual((await self.call("get_timeline", handle="NASA"))["posts"], [])
        self.assertEqual(stub.call_count, 2)
