"""联网开关 + web_search / web_fetch 测试。"""

import json
import os
import socket
import sys
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from chxhx import web
from chxhx.agent import run_agent
from chxhx.config import Config
from chxhx.errors import ToolError
from chxhx.sessions import new_session
from chxhx.tools import ToolContext, execute_tool
from tests.fake_server import FakeDeepSeekServer
from tests.support import cleanup, make_temp

SEARCH_HTML = """
<html><body>
<div class="result results_links results_links_deep web-result">
  <h2 class="result__title">
    <a rel="nofollow" class="result__a" href="//duckduckgo.com/l/?uddg=https%3A%2F%2Fexample.com%2Fdocs&amp;rut=abc">Example Docs</a>
  </h2>
  <a class="result__snippet" href="https://example.com/docs">这是 <b>示例</b> 文档摘要。</a>
</div>
<div class="result results_links">
  <a rel="nofollow" class="result__a" href="https://python.org/about">Python</a>
  <a class="result__snippet">Python 官网。</a>
</div>
</body></html>
"""

PAGE_HTML = """<html><head><title>示例页面</title>
<style>body{color:red}</style></head>
<body><script>var x = 1;</script>
<h1>标题</h1><p>第一段 &amp; 内容。</p><p>第二段。</p></body></html>
"""


class CheckUrlTests(unittest.TestCase):
    def test_blocks_unsafe_targets(self):
        for url in (
            "file:///etc/passwd",
            "ftp://example.com/a",
            "http://localhost:8080/x",
            "http://127.0.0.1/x",
            "http://192.168.1.1/router",
            "http://10.0.0.5/",
            "http://169.254.169.254/latest/meta-data",
            "http://[::1]/",
            "http://router.local/",
            "https://user:pass@example.com/x",
            "",
        ):
            with self.assertRaises(ToolError, msg=url):
                web.check_url(url)

    def test_allows_public(self):
        url, host = web.check_url("https://example.com/a/b?c=1")
        self.assertEqual(host, "example.com")
        self.assertTrue(url.startswith("https://example.com"))


class ParseSearchTests(unittest.TestCase):
    def test_parse_results(self):
        results = web.parse_search_html(SEARCH_HTML, limit=5)
        self.assertEqual(len(results), 2)
        self.assertEqual(results[0]["url"], "https://example.com/docs")
        self.assertEqual(results[0]["title"], "Example Docs")
        self.assertIn("示例", results[0]["snippet"])
        self.assertEqual(results[1]["url"], "https://python.org/about")

    def test_html_to_text(self):
        text = web.html_to_text(PAGE_HTML)
        self.assertIn("标题", text)
        self.assertIn("第一段 & 内容。", text)
        self.assertNotIn("var x", text)
        self.assertNotIn("<h1>", text)


class WebFetchTests(unittest.TestCase):
    def test_fetch_converts_html(self):
        with mock.patch.object(web, "http_get", return_value=(
            "https://example.com/a", "text/html; charset=utf-8", PAGE_HTML,
        )):
            final_url, title, text = web.web_fetch("https://example.com/a")
        self.assertEqual(final_url, "https://example.com/a")
        self.assertEqual(title, "示例页面")
        self.assertIn("第一段", text)

    def test_fetch_rejects_unsupported_type(self):
        with mock.patch.object(web, "http_get", return_value=(
            "https://example.com/a", "application/zip", "PK",
        )):
            with self.assertRaises(ToolError):
                web.web_fetch("https://example.com/a")

    def test_search_parses_first_endpoint(self):
        with mock.patch.object(web, "http_get", return_value=(
            "https://html.duckduckgo.com/html/?q=x", "text/html", SEARCH_HTML,
        )) as mocked:
            results = web.web_search("示例", 3)
        self.assertEqual(len(results), 2)
        self.assertTrue(mocked.called)

    def test_search_reports_failure(self):
        def boom(*args, **kwargs):
            raise ToolError("抓取失败：HTTP 403")
        with mock.patch.object(web, "http_get", side_effect=boom):
            with self.assertRaises(ToolError) as ctx:
                web.web_search("示例")
        self.assertIn("搜索失败", str(ctx.exception))


class WebToolGateTests(unittest.TestCase):
    def setUp(self):
        self.tmp = make_temp("chxhx-web-")
        self.workspace = self.tmp / "ws"
        self.workspace.mkdir()
        self.env = mock.patch.dict(os.environ, {"CHXHX_HOME": str(self.tmp / "home")}, clear=False)
        self.env.start()

    def tearDown(self):
        self.env.stop()
        cleanup(self.tmp)

    def test_tool_blocked_when_disabled(self):
        ctx = ToolContext(workspace=self.workspace, config=Config(web_access=False), assume_yes=True)
        result = execute_tool(ctx, "web_search", {"query": "python", "reason": "查文档"})
        self.assertTrue(result.startswith("错误"), result)
        self.assertIn("web_access", result)
        result = execute_tool(ctx, "web_fetch", {"url": "https://example.com"})
        self.assertTrue(result.startswith("错误"), result)

    def test_tool_allowed_when_enabled(self):
        ctx = ToolContext(workspace=self.workspace, config=Config(web_access=True), assume_yes=True)
        with mock.patch("chxhx.tools.web_search_query", return_value=[
            {"title": "Example", "url": "https://example.com", "snippet": "摘要"},
        ]):
            result = execute_tool(ctx, "web_search", {"query": "example"})
        self.assertIn("https://example.com", result)
        self.assertIn("不可信", result)
        with mock.patch("chxhx.tools.web_fetch_page", return_value=(
            "https://example.com/a", "示例", "正文内容",
        )):
            result = execute_tool(ctx, "web_fetch", {"url": "https://example.com/a"})
        self.assertIn("正文内容", result)
        self.assertIn("不可信", result)

    def test_agent_hides_web_tools_when_disabled(self):
        server = FakeDeepSeekServer([
            {"tool": {"name": "finish", "args": {"summary": "完成"}}},
        ])
        with server:
            cfg = Config(api_key="sk-test", base_url=server.base_url, auto_verify=False,
                         auto_snapshot=False, web_access=False)
            result = run_agent(
                self.workspace, "什么都不做", cfg, mode="code",
                session=new_session(self.workspace, "code", "web"),
            )
        self.assertTrue(result.ok, result.error)
        names = [tool["function"]["name"] for tool in server.requests[0]["tools"]]
        self.assertNotIn("web_search", names)
        self.assertNotIn("web_fetch", names)
        self.assertIn("write_file", names)

    def test_agent_exposes_web_tools_when_enabled(self):
        server = FakeDeepSeekServer([
            {"tool": {"name": "finish", "args": {"summary": "完成"}}},
        ])
        with server:
            cfg = Config(api_key="sk-test", base_url=server.base_url, auto_verify=False,
                         auto_snapshot=False, web_access=True)
            result = run_agent(
                self.workspace, "什么都不做", cfg, mode="code",
                session=new_session(self.workspace, "code", "web"),
            )
        self.assertTrue(result.ok, result.error)
        names = [tool["function"]["name"] for tool in server.requests[0]["tools"]]
        self.assertIn("web_search", names)
        self.assertIn("web_fetch", names)

    def test_every_tool_schema_has_reason(self):
        from chxhx.tools import TOOL_SCHEMAS
        for schema in TOOL_SCHEMAS:
            props = schema["function"]["parameters"]["properties"]
            self.assertIn("reason", props, schema["function"]["name"])
            self.assertEqual(props["reason"]["type"], "string")


if __name__ == "__main__":
    unittest.main()
