import os
import sys
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from chxhx.agent import run_agent
from chxhx.config import Config
from chxhx.sessions import load_session, new_session
from tests.fake_server import FakeDeepSeekServer
from tests.support import cleanup, make_temp


def actions():
    return [
        {"tool": {"name": "write_file", "args": {
            "path": "hello.py",
            "content": "def add(a, b):\n    return a + b\n",
        }}},
        {"tool": {"name": "write_file", "args": {
            "path": "test_hello.py",
            "content": (
                "import unittest\n"
                "from hello import add\n\n"
                "class T(unittest.TestCase):\n"
                "    def test_add(self):\n"
                "        self.assertEqual(add(2, 3), 5)\n\n"
                "if __name__ == '__main__':\n"
                "    unittest.main()\n"
            ),
        }}},
        {"tool": {"name": "run_tests", "args": {}}},
        {"tool": {"name": "finish", "args": {"summary": "实现了 add 并添加测试。"}}},
    ]


class AgentTests(unittest.TestCase):
    def setUp(self):
        self.tmp = make_temp("chxhx-agent-")
        self.workspace = self.tmp / "workspace"
        self.workspace.mkdir()
        self.env = mock.patch.dict(os.environ, {
            "CHXHX_HOME": str(self.tmp / "home"),
            "CHXHX_WORKSPACE": str(self.workspace),
            "CHXHX_MATERIALS": str(self.tmp / "materials"),
        }, clear=False)
        self.env.start()
        self.cfg = Config(api_key="sk-test", auto_verify=True)

    def tearDown(self):
        self.env.stop()
        cleanup(self.tmp)

    def test_code_agent_loop(self):
        server = FakeDeepSeekServer(actions())
        with server:
            self.cfg.base_url = server.base_url
            session = new_session(self.workspace, "code", "test")
            result = run_agent(
                self.workspace, "实现 add 函数并写测试", self.cfg,
                mode="code", session=session,
            )
        self.assertTrue(result.ok, result.error + "\n" + result.summary)
        self.assertTrue((self.workspace / "hello.py").exists())
        self.assertTrue((self.workspace / "test_hello.py").exists())
        self.assertIn("退出码：0", result.tests.get("result", ""))
        self.assertTrue(result.session_path.exists())
        loaded = load_session(result.session_id)
        self.assertIsNotNone(loaded)
        self.assertTrue(loaded.messages)

    def test_readonly_ask(self):
        server = FakeDeepSeekServer([{"content": "这是只读回答。"}])
        with server:
            self.cfg.base_url = server.base_url
            result = run_agent(
                self.workspace, "解释代码", self.cfg, mode="ask",
                session=new_session(self.workspace, "ask", "q"),
            )
        self.assertTrue(result.ok)
        self.assertEqual(result.summary, "这是只读回答。")
        self.assertFalse((self.workspace / "hello.py").exists())

    def test_limit_reached_reports_resume(self):
        server = FakeDeepSeekServer([
            {"tool": {"name": "write_file", "args": {"path": "only.txt", "content": "x"}}},
        ])
        with server:
            self.cfg.base_url = server.base_url
            result = run_agent(
                self.workspace, "写一个文件但不要结束", self.cfg,
                mode="code", max_steps=1,
                session=new_session(self.workspace, "code", "limit"),
            )
        self.assertFalse(result.ok)
        self.assertTrue(result.limit_reached)
        self.assertIn("最大步数", result.error)
        self.assertIn("chat --resume", result.error)
        self.assertTrue((self.workspace / "only.txt").exists())

    def test_api_error_still_saves_session(self):
        """ApiError 时本轮上下文也要落盘，--resume 不能丢（漏洞5）。"""
        from chxhx.errors import AgentError

        server = FakeDeepSeekServer([
            {"tool": {"name": "write_file", "args": {"path": "a.txt", "content": "x"}}},
            {"status": 401, "error": "invalid api key"},
        ])
        session = new_session(self.workspace, "code", "api-error")
        with server:
            self.cfg.base_url = server.base_url
            with self.assertRaises(AgentError) as ctx:
                run_agent(self.workspace, "写文件", self.cfg, mode="code", session=session)
        error = ctx.exception
        self.assertTrue(getattr(error, "session_id", ""), "AgentError 没带 session_id")
        loaded = load_session(error.session_id)
        self.assertIsNotNone(loaded, "会话没有落盘")
        self.assertTrue(loaded.messages, "会话消息为空")
        # 本轮已经发生的工具调用必须留在上下文里
        joined = str(loaded.messages)
        self.assertIn("a.txt", joined)
        self.assertTrue((self.workspace / "a.txt").exists())

    def test_metrics_are_reported(self):
        """模型调用后要展示延迟和 tok/s。"""
        from chxhx.agent import _format_metrics

        text = _format_metrics(2.0, {"completion_tokens": 100, "total_tokens": 150})
        self.assertIn("延迟 2.00s", text)
        self.assertIn("50.0 tok/s", text)
        self.assertIn("输出 100 tok", text)
        # 没有 completion_tokens 时退回 total_tokens
        text = _format_metrics(1.0, {"total_tokens": 40})
        self.assertIn("40.0 tok/s", text)
        self.assertIn("共 40 tok", text)

    def test_chat_result_exposes_elapsed_and_speed(self):
        from chxhx.api import ChatResult

        result = ChatResult(message={}, usage={"completion_tokens": 50}, elapsed=2.0)
        self.assertAlmostEqual(result.tokens_per_second, 25.0)

    def test_text_only_is_not_a_deliverable(self):
        server = FakeDeepSeekServer([
            {"content": "<html><body>Minecraft</body></html>"},
            {"content": "代码已经给你了。"},
        ])
        with server:
            self.cfg.base_url = server.base_url
            result = run_agent(
                self.workspace, "写一个 Minecraft 网页", self.cfg,
                mode="code", session=new_session(self.workspace, "code", "text-only"),
            )
        self.assertFalse(result.ok)
        self.assertTrue(result.no_tool_failure)
        self.assertIn("没有调用 write_file", result.error)
        self.assertEqual(list(self.workspace.iterdir()), [])


if __name__ == "__main__":
    unittest.main()
