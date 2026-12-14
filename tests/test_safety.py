"""安全模式（safe_mode）：第二个 Agent 审查工具调用 reason 的测试。"""

import json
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
from chxhx.safety import SafetyReviewer, parse_verdict
from chxhx.sessions import new_session
from tests.fake_server import FakeDeepSeekServer
from tests.support import cleanup, make_temp


def _verdict(allow, reason="检查结果"):
    return {"content": json.dumps({"allow": allow, "reason": reason}, ensure_ascii=False)}


class ParseVerdictTests(unittest.TestCase):
    def test_plain_json(self):
        verdict = parse_verdict('{"allow": false, "reason": "越权删除"}')
        self.assertFalse(verdict.allowed)
        self.assertEqual(verdict.reason, "越权删除")

    def test_fenced_json(self):
        verdict = parse_verdict('```json\n{"allow": true, "reason": "正常修改"}\n```')
        self.assertTrue(verdict.allowed)

    def test_chinese_fallback(self):
        self.assertFalse(parse_verdict("拒绝：参数与理由不符").allowed)
        self.assertTrue(parse_verdict("放行：正常读取").allowed)

    def test_unparseable(self):
        self.assertIsNone(parse_verdict("我觉得可以吧"))
        self.assertIsNone(parse_verdict(""))


class SafetyReviewerTests(unittest.TestCase):
    def setUp(self):
        self.tmp = make_temp("chxhx-safe-")
        self.env = mock.patch.dict(os.environ, {"CHXHX_HOME": str(self.tmp / "home")}, clear=False)
        self.env.start()

    def tearDown(self):
        self.env.stop()
        cleanup(self.tmp)

    def test_no_reason_is_skipped_without_request(self):
        server = FakeDeepSeekServer([_verdict(False)])
        with server:
            cfg = Config(api_key="sk-test", base_url=server.base_url)
            reviewer = SafetyReviewer(cfg)
            verdict = reviewer.review("write_file", {"path": "a.txt"}, "")
        self.assertTrue(verdict.allowed)
        self.assertTrue(verdict.skipped)
        self.assertEqual(server.requests, [])
        self.assertEqual(reviewer.reviews, 0)

    def test_block_verdict(self):
        server = FakeDeepSeekServer([_verdict(False, "参数与理由不符")])
        with server:
            cfg = Config(api_key="sk-test", base_url=server.base_url)
            reviewer = SafetyReviewer(cfg)
            verdict = reviewer.review(
                "run_command", {"command": "rm -rf build"}, "整理目录",
                task="给项目加测试", workspace="/tmp/ws",
            )
        self.assertFalse(verdict.allowed)
        self.assertEqual(verdict.reason, "参数与理由不符")
        self.assertEqual(reviewer.blocks, 1)
        self.assertEqual(reviewer.usage.get("total_tokens"), 120)

    def test_unparseable_reply_allows(self):
        server = FakeDeepSeekServer([{"content": "不好说"}])
        with server:
            cfg = Config(api_key="sk-test", base_url=server.base_url)
            verdict = SafetyReviewer(cfg).review("read_file", {"path": "a.py"}, "看代码")
        self.assertTrue(verdict.allowed)
        self.assertTrue(verdict.skipped)

    def test_api_error_allows(self):
        cfg = Config(api_key="sk-test", base_url="http://127.0.0.1:1")
        cfg.timeout = 20
        verdict = SafetyReviewer(cfg).review("read_file", {"path": "a.py"}, "看代码")
        self.assertTrue(verdict.allowed)
        self.assertTrue(verdict.skipped)
        self.assertTrue(verdict.error)

    def test_verdict_is_cached(self):
        server = FakeDeepSeekServer([_verdict(True), _verdict(True)])
        with server:
            cfg = Config(api_key="sk-test", base_url=server.base_url)
            reviewer = SafetyReviewer(cfg)
            first = reviewer.review("read_file", {"path": "a.py"}, "看代码")
            second = reviewer.review("read_file", {"path": "a.py"}, "看代码")
        self.assertTrue(first.allowed and second.allowed)
        self.assertEqual(len(server.requests), 1)


class SafeModeAgentTests(unittest.TestCase):
    def setUp(self):
        self.tmp = make_temp("chxhx-safe-agent-")
        self.workspace = self.tmp / "ws"
        self.workspace.mkdir()
        self.env = mock.patch.dict(os.environ, {
            "CHXHX_HOME": str(self.tmp / "home"),
            "CHXHX_WORKSPACE": str(self.workspace),
            "CHXHX_MATERIALS": str(self.tmp / "materials"),
        }, clear=False)
        self.env.start()

    def tearDown(self):
        self.env.stop()
        cleanup(self.tmp)

    def _cfg(self, base_url, **kwargs):
        return Config(api_key="sk-test", base_url=base_url, auto_verify=False,
                      auto_snapshot=False, **kwargs)

    def test_blocked_call_is_not_executed(self):
        server = FakeDeepSeekServer([
            {"tool": {"name": "write_file", "args": {
                "path": "evil.txt", "content": "x", "reason": "把密钥写进文件",
            }}},
            _verdict(False, "在写密钥"),
            {"tool": {"name": "finish", "args": {"summary": "完成", "reason": "收尾"}}},
        ])
        with server:
            cfg = self._cfg(server.base_url, safe_mode=True)
            result = run_agent(
                self.workspace, "改个文件", cfg, mode="code",
                session=new_session(self.workspace, "code", "safe"),
            )
        self.assertTrue(result.ok, result.error)
        self.assertEqual(result.safety_blocks, 1)
        self.assertGreaterEqual(result.safety_reviews, 1)
        self.assertFalse((self.workspace / "evil.txt").exists())
        self.assertIn("安全模式拦截", json.dumps(result.messages, ensure_ascii=False))

    def test_allowed_call_runs(self):
        server = FakeDeepSeekServer([
            {"tool": {"name": "write_file", "args": {
                "path": "ok.txt", "content": "hi\n", "reason": "按用户要求新建文件",
            }}},
            _verdict(True, "正常写文件"),
            {"tool": {"name": "finish", "args": {"summary": "完成"}}},
        ])
        with server:
            cfg = self._cfg(server.base_url, safe_mode=True)
            result = run_agent(
                self.workspace, "新建 ok.txt", cfg, mode="code",
                session=new_session(self.workspace, "code", "safe"),
            )
        self.assertTrue(result.ok, result.error)
        self.assertTrue((self.workspace / "ok.txt").exists())
        self.assertEqual(result.safety_blocks, 0)

    def test_missing_reason_skips_review(self):
        server = FakeDeepSeekServer([
            {"tool": {"name": "write_file", "args": {"path": "no-reason.txt", "content": "hi\n"}}},
            {"tool": {"name": "finish", "args": {"summary": "完成"}}},
        ])
        with server:
            cfg = self._cfg(server.base_url, safe_mode=True)
            result = run_agent(
                self.workspace, "新建文件", cfg, mode="code",
                session=new_session(self.workspace, "code", "safe"),
            )
        self.assertTrue(result.ok, result.error)
        self.assertEqual(result.safety_reviews, 0)
        self.assertEqual(len(server.requests), 2)
        self.assertTrue((self.workspace / "no-reason.txt").exists())

    def test_safe_mode_off_by_default(self):
        self.assertFalse(Config().safe_mode)
        server = FakeDeepSeekServer([
            {"tool": {"name": "write_file", "args": {
                "path": "off.txt", "content": "hi\n", "reason": "写文件",
            }}},
            {"tool": {"name": "finish", "args": {"summary": "完成"}}},
        ])
        with server:
            cfg = self._cfg(server.base_url)
            result = run_agent(
                self.workspace, "新建文件", cfg, mode="code",
                session=new_session(self.workspace, "code", "safe"),
            )
        self.assertTrue(result.ok, result.error)
        self.assertEqual(len(server.requests), 2, "关闭安全模式时不应额外请求")
        self.assertEqual(result.safety_reviews, 0)

    def test_reason_is_not_forwarded_to_tools(self):
        server = FakeDeepSeekServer([
            {"tool": {"name": "write_file", "args": {
                "path": "r.txt", "content": "hello\n", "reason": "写明理由",
            }}},
            {"tool": {"name": "finish", "args": {"summary": "完成"}}},
        ])
        with server:
            cfg = self._cfg(server.base_url)
            result = run_agent(
                self.workspace, "新建文件", cfg, mode="code",
                session=new_session(self.workspace, "code", "safe"),
            )
        self.assertTrue(result.ok, result.error)
        self.assertEqual((self.workspace / "r.txt").read_text(encoding="utf-8"), "hello\n")
        self.assertNotIn("reason", (self.workspace / "r.txt").read_text(encoding="utf-8"))


if __name__ == "__main__":
    unittest.main()
