"""chat 续聊回归测试：用户新消息必须真的发给模型。

历史 bug：run_agent(history=...) 分支只把旧会话放进 messages，
新构造的 user_content 既没 append 也没替换，用户的输入被静默丢弃，
模型只会接着旧会话继续输出文本。
"""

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
from chxhx.sessions import load_session, new_session
from tests.fake_server import FakeDeepSeekServer
from tests.support import cleanup, make_temp


def _texts(payload):
    """把一次请求里所有 message 的文本拍平，方便断言。"""
    parts = []
    for message in payload.get("messages") or []:
        content = message.get("content")
        if isinstance(content, str):
            parts.append(content)
        elif isinstance(content, list):
            for item in content:
                if isinstance(item, dict) and item.get("type") == "text":
                    parts.append(item.get("text") or "")
    return "\n".join(parts)


class ChatResumeTests(unittest.TestCase):
    def setUp(self):
        self.tmp = make_temp("chxhx-resume-")
        self.workspace = self.tmp / "workspace"
        self.workspace.mkdir()
        self.env = mock.patch.dict(os.environ, {
            "CHXHX_HOME": str(self.tmp / "home"),
            "CHXHX_WORKSPACE": str(self.workspace),
            "CHXHX_MATERIALS": str(self.tmp / "materials"),
        }, clear=False)
        self.env.start()
        self.cfg = Config(api_key="sk-test", auto_verify=False, auto_snapshot=False)

    def tearDown(self):
        self.env.stop()
        cleanup(self.tmp)

    def _first_turn(self):
        server = FakeDeepSeekServer([
            {"tool": {"name": "write_file", "args": {
                "path": "greeting.py", "content": "def hi():\n    return 'hi'\n",
            }}},
            {"tool": {"name": "finish", "args": {"summary": "写了 greeting.py"}}},
        ])
        with server:
            self.cfg.base_url = server.base_url
            session = new_session(self.workspace, "code", "续聊")
            result = run_agent(
                self.workspace, "写一个 greeting 模块", self.cfg,
                mode="code", session=session,
            )
        self.assertTrue(result.ok, result.error)
        return result

    def test_new_user_message_reaches_model(self):
        first = self._first_turn()
        stored = load_session(first.session_id)
        self.assertTrue(stored.messages)
        second_server = FakeDeepSeekServer([
            {"tool": {"name": "finish", "args": {"summary": "第二轮完成"}}},
        ])
        with second_server:
            self.cfg.base_url = second_server.base_url
            result = run_agent(
                self.workspace, "把 greeting 改成支持传入名字", self.cfg,
                mode="code", session=stored, history=stored.messages,
            )
        self.assertTrue(result.ok, result.error)
        self.assertTrue(second_server.requests, "第二轮没有任何 API 请求")
        payload = second_server.requests[0]
        texts = _texts(payload)
        self.assertIn("把 greeting 改成支持传入名字", texts)
        self.assertIn("写一个 greeting 模块", texts, "旧会话内容应保留在上下文里")
        roles = [message.get("role") for message in payload["messages"]]
        self.assertEqual(roles[0], "system")
        self.assertEqual(roles[-1], "user", "新用户消息必须是最新一条 user 消息")

    def test_new_message_is_persisted_in_session(self):
        first = self._first_turn()
        stored = load_session(first.session_id)
        second_server = FakeDeepSeekServer([
            {"tool": {"name": "finish", "args": {"summary": "第二轮完成"}}},
        ])
        with second_server:
            self.cfg.base_url = second_server.base_url
            result = run_agent(
                self.workspace, "第二轮需求：加测试", self.cfg,
                mode="code", session=stored, history=stored.messages,
            )
        self.assertTrue(result.ok, result.error)
        saved = load_session(result.session_id)
        joined = json.dumps(saved.messages, ensure_ascii=False)
        self.assertIn("第二轮需求：加测试", joined)

    def test_materials_injected_only_once(self):
        """续聊时 materials 正文不能注入两遍（漏洞6）。"""
        materials = self.tmp / "materials"
        materials.mkdir(parents=True, exist_ok=True)
        marker = "UNIQUE_MATERIAL_MARKER_12345"
        (materials / "note.txt").write_text(marker + "\n", encoding="utf-8")

        first = self._first_turn()
        stored = load_session(first.session_id)
        second_server = FakeDeepSeekServer([
            {"tool": {"name": "finish", "args": {"summary": "第二轮完成"}}},
        ])
        with second_server:
            self.cfg.base_url = second_server.base_url
            result = run_agent(
                self.workspace, "继续", self.cfg,
                mode="code", session=stored, history=stored.messages,
            )
        self.assertTrue(result.ok, result.error)
        payload = second_server.requests[0]
        texts = _texts(payload)
        self.assertEqual(texts.count(marker), 1, "materials 正文被注入了多次")

    def test_history_without_system_prompt_gets_one(self):
        """旧会话如果丢了 system 消息，续聊时要补回来。"""
        first = self._first_turn()
        stored = load_session(first.session_id)
        history = [m for m in stored.messages if m.get("role") != "system"]
        second_server = FakeDeepSeekServer([
            {"tool": {"name": "finish", "args": {"summary": "ok"}}},
        ])
        with second_server:
            self.cfg.base_url = second_server.base_url
            result = run_agent(
                self.workspace, "继续", self.cfg,
                mode="code", session=stored, history=history,
            )
        self.assertTrue(result.ok, result.error)
        payload = second_server.requests[0]
        self.assertEqual(payload["messages"][0]["role"], "system")
        self.assertTrue(payload["messages"][0]["content"].strip())


if __name__ == "__main__":
    unittest.main()
